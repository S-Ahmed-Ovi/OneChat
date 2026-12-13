"""Unit tests for pure core modules (crypto, tokens, origins, keys, storage, ids)."""
from __future__ import annotations

import base64
import os
import time
import uuid

import pytest

from onechat.core import crypto, ids, redis_keys
from onechat.core.origins import InvalidOrigin, normalize_origin, origin_allowed
from onechat.core.tokens import AUD_CONSOLE, AUD_WIDGET, TokenError, TokenService, hash_refresh_token, new_refresh_token
from onechat.storage.service import LocalBackend, StorageError, StorageService


# ----------------------------------------------------------------------------- crypto
@pytest.fixture
def keys():
    return crypto.LocalKeyProvider.from_env_value(crypto.LocalKeyProvider.generate_env_value("local-1"))


def test_seal_and_open_roundtrip(keys):
    sealed = crypto.seal("sk-live-abcdef123456", row_id="r1", provider_id="p1", keys=keys)
    assert b"sk-live" not in sealed.ciphertext and sealed.kek_id == "local-1"
    assert crypto.open_sealed(sealed, row_id="r1", provider_id="p1", keys=keys) == "sk-live-abcdef123456"


def test_ciphertext_is_bound_to_its_row(keys):
    sealed = crypto.seal("secret-value-1", row_id="r1", provider_id="p1", keys=keys)
    with pytest.raises(crypto.CryptoError):
        crypto.open_sealed(sealed, row_id="r2", provider_id="p1", keys=keys)
    with pytest.raises(crypto.CryptoError):
        crypto.open_sealed(sealed, row_id="r1", provider_id="p2", keys=keys)


def test_kek_rotation_rewraps_without_touching_ciphertext():
    old = crypto.LocalKeyProvider.generate_env_value("local-1")
    new = crypto.LocalKeyProvider.generate_env_value("local-2")
    before = crypto.LocalKeyProvider.from_env_value(old)
    sealed = crypto.seal("secret-value-2", row_id="r", provider_id="p", keys=before)
    after = crypto.LocalKeyProvider.from_env_value(f"{new},{old}")      # local-2 active, local-1 still readable
    rotated = crypto.rewrap(sealed, after)
    assert rotated.kek_id == "local-2" and rotated.ciphertext == sealed.ciphertext
    only_new = crypto.LocalKeyProvider.from_env_value(new)
    assert crypto.open_sealed(rotated, row_id="r", provider_id="p", keys=only_new) == "secret-value-2"
    with pytest.raises(crypto.CryptoError):
        crypto.open_sealed(sealed, row_id="r", provider_id="p", keys=only_new)


def test_errors_never_contain_key_material(keys):
    sealed = crypto.seal("sk-very-secret-9999", row_id="r", provider_id="p", keys=keys)
    with pytest.raises(crypto.CryptoError) as info:
        crypto.open_sealed(sealed, row_id="x", provider_id="p", keys=keys)
    assert "sk-very-secret" not in str(info.value)


def test_fingerprint_and_last4():
    pepper = os.urandom(32)
    assert crypto.fingerprint("abc-key-1", pepper) == crypto.fingerprint("abc-key-1", pepper)
    assert crypto.fingerprint("abc-key-1", pepper) != crypto.fingerprint("abc-key-2", pepper)
    assert crypto.last4("sk-1234567890") == "7890"
    assert crypto.last4("short") == "****"


def test_bad_kek_config_is_rejected():
    with pytest.raises(ValueError):
        crypto.LocalKeyProvider.from_env_value("")
    with pytest.raises(ValueError):
        crypto.LocalKeyProvider.from_env_value("k:" + base64.b64encode(b"short").decode())


# ----------------------------------------------------------------------------- tokens
@pytest.fixture(scope="module")
def tokens():
    return TokenService.from_env_value(TokenService.generate_env_value("k1"))


def test_console_token_roundtrip(tokens):
    tok = tokens.issue_console("user-1", platform_admin=True)
    claims = tokens.verify(tok, AUD_CONSOLE)
    assert claims["sub"] == "user-1" and claims["pa"] is True


def test_temporary_password_marks_the_token(tokens):
    plain = tokens.verify(tokens.issue_console("u", platform_admin=False), AUD_CONSOLE)
    assert "pwc" not in plain
    marked = tokens.verify(tokens.issue_console("u", platform_admin=False, must_change_password=True), AUD_CONSOLE)
    assert marked["pwc"] is True


def test_temporary_passwords_are_readable_and_pass_the_policy():
    pytest.importorskip("argon2")
    from onechat.core import passwords
    from onechat.services.auth import TEMP_PASSWORD_ALPHABET, temporary_password
    seen = {temporary_password() for _ in range(200)}
    assert len(seen) == 200
    for p in seen:
        groups = p.split("-")
        assert len(groups) == 4 and all(len(g) == 4 for g in groups)
        assert set(p.replace("-", "")) <= set(TEMP_PASSWORD_ALPHABET) and not set("0O1lI") & set(p)
        assert passwords.check_policy(p) is None


def test_widget_token_cannot_be_used_on_console_routes(tokens):
    tok = tokens.issue_widget(tenant_id="t", widget_key_id="k", origin="https://a.example", visitor="v")
    assert tokens.verify(tok, AUD_WIDGET)["tid"] == "t"
    with pytest.raises(TokenError):
        tokens.verify(tok, AUD_CONSOLE)


def test_expired_and_tampered_tokens_fail(tokens):
    old = tokens.issue_console("u", platform_admin=False, now=time.time() - 3600)
    with pytest.raises(TokenError):
        tokens.verify(old, AUD_CONSOLE)
    good = tokens.issue_console("u", platform_admin=False)
    head, body, sig = good.split(".")
    forged_body = base64.urlsafe_b64encode(base64.urlsafe_b64decode(body + "==").replace(b'"pa":false', b'"pa":true')).decode().rstrip("=")
    with pytest.raises(TokenError):
        tokens.verify(f"{head}.{forged_body}.{sig}", AUD_CONSOLE)


def test_key_rotation_old_tokens_still_verify():
    k_old = TokenService.generate_env_value("k1")
    k_new = TokenService.generate_env_value("k2")
    old_svc = TokenService.from_env_value(k_old)
    tok = old_svc.issue_console("u", platform_admin=False)
    rotated = TokenService.from_env_value(f"{k_new},{k_old}")
    assert rotated.verify(tok, AUD_CONSOLE)["sub"] == "u"
    assert TokenService.from_env_value(k_new).issue_console("u", platform_admin=False).count(".") == 2
    with pytest.raises(TokenError):
        TokenService.from_env_value(k_new).verify(tok, AUD_CONSOLE)


def test_refresh_tokens_are_random_and_hashed():
    a, ha = new_refresh_token()
    b, hb = new_refresh_token()
    assert a != b and ha != hb and len(ha) == 32
    assert hash_refresh_token(a) == ha


# ----------------------------------------------------------------------------- origins
@pytest.mark.parametrize("raw,expected", [
    ("https://Acme.Example/", "https://acme.example"),
    ("https://acme.example:443", "https://acme.example"),
    ("https://acme.example:8443", "https://acme.example:8443"),
    ("http://localhost:5173", "http://localhost:5173"),
    ("https://bücher.example", "https://xn--bcher-kva.example"),
])
def test_origin_normalisation(raw, expected):
    assert normalize_origin(raw) == expected


@pytest.mark.parametrize("raw", [
    "acme.example", "ftp://acme.example", "https://acme.example/path", "https://*.acme.example",
    "http://acme.example", "https://user:pw@acme.example", "https://203.0.113.7", "https://acme.example?x=1", "",
])
def test_origin_rejections(raw):
    with pytest.raises(InvalidOrigin):
        normalize_origin(raw)


def test_origin_allowed_matches_normalised_forms():
    allowed = [normalize_origin("https://www.acme.example")]
    assert origin_allowed("https://WWW.acme.example", allowed)
    assert not origin_allowed("https://evil.example", allowed)
    assert not origin_allowed(None, allowed)
    assert not origin_allowed("null", allowed)


# ----------------------------------------------------------------------------- redis keys and ids
def test_tenant_keys_are_namespaced_and_validated():
    tid = uuid.uuid4()
    assert redis_keys.versions(tid) == f"t:{{{tid}}}:ver"
    assert redis_keys.t(str(tid).upper(), "l1", "abc").startswith(f"t:{{{tid}}}:")
    with pytest.raises(ValueError):
        redis_keys.t("not-a-uuid", "x")
    with pytest.raises(ValueError):
        redis_keys.t(tid, "a{b}")
    assert redis_keys.rate_limit_ip("h").startswith("p:")


def test_uuid7_is_time_ordered_and_valid():
    a = ids.uuid7()
    time.sleep(0.002)
    b = ids.uuid7()
    assert a.version == 7 and b.version == 7 and a.variant == uuid.RFC_4122
    assert a.int < b.int


def test_widget_public_key_format():
    import re
    assert re.fullmatch(r"oc_pk_[A-Za-z0-9]{24}", ids.widget_public_key())


# ----------------------------------------------------------------------------- storage
@pytest.fixture
def storage(tmp_path):
    return StorageService(LocalBackend(tmp_path), signing_key=os.urandom(32))


def test_storage_keys_are_tenant_prefixed(storage):
    tid = uuid.uuid4()
    key = storage.key(tid, "uploads", "abc.pdf")
    assert key == f"tenants/{tid}/uploads/abc.pdf"
    for bad in ("../x.pdf", "a/b.pdf", ".hidden", "x" * 300):
        with pytest.raises(StorageError):
            storage.key(tid, "uploads", bad)
    with pytest.raises(StorageError):
        storage.key(tid, "secrets", "a.txt")


def test_storage_refuses_other_tenants_keys(storage):
    a, b = uuid.uuid4(), uuid.uuid4()
    key_b = storage.key(b, "uploads", "b.pdf")
    storage.write(b, key_b, iter([b"hello"]), max_bytes=100)
    with pytest.raises(StorageError):
        storage.open(a, key_b)
    with pytest.raises(StorageError):
        storage.delete(a, key_b)
    with storage.open(b, key_b) as fh:
        assert fh.read() == b"hello"


def test_storage_enforces_size_while_streaming(storage, tmp_path):
    tid = uuid.uuid4()
    key = storage.key(tid, "uploads", "big.bin")
    chunks = (b"x" * 1024 for _ in range(10))
    with pytest.raises(StorageError):
        storage.write(tid, key, chunks, max_bytes=5000)
    assert not storage.backend.exists(key)
    assert not any(p.name.startswith("big.bin.part") for p in tmp_path.rglob("*"))


def test_storage_provision_and_destroy(storage):
    tid = uuid.uuid4()
    storage.provision(tid)
    storage.write(tid, storage.key(tid, "uploads", "a.txt"), iter([b"1"]), 10)
    storage.write(tid, storage.key(tid, "branding", "logo.png"), iter([b"2"]), 10)
    other = uuid.uuid4()
    storage.provision(other)
    storage.write(other, storage.key(other, "uploads", "keep.txt"), iter([b"3"]), 10)
    assert storage.destroy(tid) == 2
    assert storage.backend.exists(storage.key(other, "uploads", "keep.txt"))


def test_signed_urls(storage):
    key = "tenants/x/uploads/a.pdf"
    q = dict(p.split("=") for p in storage.sign(key, ttl_s=60, now=1000).split("&"))
    assert storage.verify_signature(key, int(q["exp"]), q["sig"], now=1030)
    assert not storage.verify_signature(key, int(q["exp"]), q["sig"], now=1100)
    assert not storage.verify_signature("tenants/y/uploads/a.pdf", int(q["exp"]), q["sig"], now=1030)


# ----------------------------------------------------------------------------- log scrubbing
def test_log_scrubber_removes_secrets():
    from onechat.core.logging import scrub
    line = ('key=sk-proj-AbCdEf123456789 anth=sk-ant-api03-XYZXYZXYZ groq=gsk_abcdefgh12345 '
            'Authorization: Bearer eyJhbGciOiJFUzI1NiJ9.payload.sig password="hunter2hunter2" api_key: abc123')
    out = scrub(line)
    for secret in ("sk-proj-AbCdEf", "sk-ant-api03", "gsk_abcdefgh", "eyJhbGciOiJFUzI1NiJ9", "hunter2", "abc123"):
        assert secret not in out, secret
    assert "Bearer [redacted]" in out and 'password="[redacted]' in out

