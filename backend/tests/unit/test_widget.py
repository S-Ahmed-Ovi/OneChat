"""Phase 5 pieces that need no web stack: brand contrast, settings validation, image re-encoding, the public widget
config and event filtering, analytics series, and the concurrency/quota Lua scripts (through redis-cli)."""
from __future__ import annotations

import io
import os
import shlex
import shutil
import subprocess
import uuid
from datetime import date

import pytest

from onechat.core.errors import ValidationFailed
from onechat.services import analytics, branding
from onechat.services.widget import _notice, _public_event, public_config

BASE = "https://chat.example.com"


# ------------------------------------------------------------------------------------------- contrast
def test_contrast_matches_wcag_reference_values():
    assert branding.contrast("#000000", "#FFFFFF") == pytest.approx(21.0, abs=0.01)
    assert branding.contrast("#777777", "#FFFFFF") == pytest.approx(4.48, abs=0.01)
    assert branding.contrast("#FFFFFF", "#FFFFFF") == pytest.approx(1.0)


@pytest.mark.parametrize("color, text", [("#A8156A", "#FFFFFF"), ("#1D4ED8", "#FFFFFF"), ("#FACC15", branding.DARK_TEXT),
                                         ("#F9A8D4", branding.DARK_TEXT), ("#FFFFFF", branding.DARK_TEXT)])
def test_text_on_brand_always_reaches_aa(color, text):
    pal = branding.brand_palette(color)
    assert pal["on_brand"] == text
    assert pal["on_brand_contrast"] >= 4.5


def test_any_hex_colour_gets_aa_text():
    import random
    rnd = random.Random(7)
    for _ in range(2000):
        c = f"#{rnd.randrange(0, 0xFFFFFF + 1):06X}"
        assert branding.brand_palette(c)["on_brand_contrast"] >= 4.5, c


# ------------------------------------------------------------------------------------------- settings
def _doc(**over):
    d = {"bot_name": "Acme Cloud Help", "brand_color": "#a8156a", "default_language": "bn",
         "welcome": {"en": "Hi!", "bn": "হ্যালো!"}, "suggestions": {"en": ["How do I reset my password?"], "bn": []},
         "topics": {"en": "Acme Cloud billing and accounts", "bn": ""},
         "widget": {"position": "bottom-left", "show_powered_by": False}, "unknown": 1}
    d.update(over)
    return d


def test_settings_are_normalised_and_unknown_keys_dropped():
    out = branding.validate_settings(_doc(), public_base=BASE)
    assert out["brand_color"] == "#A8156A"
    assert out["widget"] == {"position": "bottom-left", "show_powered_by": False, "logo_url": None, "avatar_url": None}
    assert "unknown" not in out
    assert out["languages"] == ["bn", "en"]
    assert out["cache"] == {"enabled": True}


@pytest.mark.parametrize("over, field", [
    ({"brand_color": "pink"}, "brand_color"),
    ({"bot_name": ""}, "bot_name"),
    ({"bot_name": "x" * 61}, "bot_name"),
    ({"welcome": {"en": "<script>alert(1)</script>"}}, "welcome.en"),
    ({"suggestions": {"en": ["a", "b", "c", "d", "e"]}}, "suggestions.en"),
    ({"widget": {"position": "top"}}, "widget.position"),
    ({"widget": {"logo_url": "https://evil.example/x.png"}}, "widget.logo_url"),
    ({"default_language": "fr"}, "default_language"),
    ({"cache": {"tau_l2": 0.5}}, "cache.tau_l2"),
])
def test_settings_rejections_name_the_field(over, field):
    with pytest.raises(ValidationFailed) as e:
        branding.validate_settings(_doc(**over), public_base=BASE)
    assert e.value.details["field"] == field


def test_uploaded_asset_urls_are_accepted():
    url = f"{BASE}/assets/brand/abc/logo-1234.png"
    out = branding.validate_settings(_doc(widget={"logo_url": url}), public_base=BASE)
    assert out["widget"]["logo_url"] == url


def test_only_answer_keys_bump_the_config_version():
    a = branding.validate_settings(_doc(), public_base=BASE)
    b = branding.validate_settings(_doc(brand_color="#123456", widget={"position": "bottom-right"}), public_base=BASE)
    assert not branding.answers_changed(a, b)
    c = branding.validate_settings(_doc(topics={"en": "Only billing", "bn": ""}), public_base=BASE)
    assert branding.answers_changed(a, c)
    assert branding.answers_changed(a, branding.validate_settings(_doc(bot_name="Other"), public_base=BASE))


def test_phase1_defaults_gain_the_full_shape():
    old = {"bot_name": "Acme Assistant", "brand_color": "#A8156A", "widget": {"position": "bottom-right"},
           "languages": ["bn", "en"], "welcome": {"en": "Hi", "bn": "হাই"}, "topics": {"en": "", "bn": ""}}
    d = branding.with_defaults(old, "Acme")
    assert d["suggestions"] == {"bn": [], "en": []}
    assert d["widget"]["show_powered_by"] is True
    branding.validate_settings(d, public_base=BASE)      # defaults are themselves valid


# ------------------------------------------------------------------------------------------- images
def _img(fmt: str, size=(600, 300)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, (168, 21, 106)).save(buf, format=fmt)
    return buf.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_images_are_reencoded_as_small_png(fmt):
    from PIL import Image
    out = branding.reencode_image(_img(fmt), "avatar")
    img = Image.open(io.BytesIO(out))
    assert img.format == "PNG" and max(img.size) <= 256


def test_non_images_and_large_files_are_refused():
    with pytest.raises(ValidationFailed):
        branding.reencode_image(b"<svg xmlns='http://www.w3.org/2000/svg'><script>x</script></svg>", "logo")
    with pytest.raises(ValidationFailed):
        branding.reencode_image(_img("GIF"), "logo")
    with pytest.raises(ValidationFailed):
        branding.reencode_image(b"\x89PNG" + b"0" * (512 * 1024 + 1), "logo")


def test_snippet_has_only_the_public_key():
    s = branding.snippet_payload("https://chat.example.com/", "oc_pk_abcdefghijklmnopqrstuvwx")
    assert s["html"] == ('<script src="https://chat.example.com/widget/onechat.js" '
                         'data-key="oc_pk_abcdefghijklmnopqrstuvwx" defer></script>')


# ------------------------------------------------------------------------------------------- widget payloads
def test_public_config_hides_server_side_settings():
    data = branding.validate_settings(_doc(cache={"tau_l2": 0.97}), public_base=BASE)
    cfg = public_config(data, "Acme Cloud")
    assert "topics" not in cfg and "cache" not in cfg
    assert cfg["on_brand"] == "#FFFFFF" and cfg["position"] == "bottom-left"
    assert set(cfg["ui"]) == {"bn", "en"} and set(cfg["ui"]["bn"]) == set(cfg["ui"]["en"])


def test_events_reaching_visitors_carry_no_debug_or_internal_ids():
    ev = _public_event({"type": "sources", "items": [{"id": 1, "doc_id": "d-1", "title": "Billing", "section": "Refunds",
                                                     "page": None, "url": None, "cited": True, "score": 0.9}]})
    assert ev == {"type": "sources", "items": [{"id": 1, "title": "Billing", "section": "Refunds", "cited": True}]}
    assert _public_event({"type": "delta", "text": "x", "debug": {"a": 1}}) == {"type": "delta", "text": "x"}


@pytest.mark.parametrize("lang", ["bn", "en"])
@pytest.mark.parametrize("kind", ["over_quota", "busy"])
def test_limit_notices_look_like_answers(kind, lang):
    evs = _notice(kind, lang, "c-1", "r-1")
    assert [e["type"] for e in evs] == ["meta", "delta", "done"]
    assert evs[1]["text"] == branding.DEFAULT_UI[lang][kind]
    assert evs[2]["outcome"] == kind


# ------------------------------------------------------------------------------------------- analytics
def test_series_is_zero_filled_and_totals_are_rates():
    rows = [{"day": date(2026, 12, 7), "answers": 10, "answered": 8, "unanswered": 2, "errors": 0, "cache_hits": 5,
             "p50_ms": 300, "p95_ms": 900, "p95_first_ms": 400, "tokens": 1000, "cost_micros": 2500,
             "thumbs_up": 3, "thumbs_down": 1}]
    s = analytics.fill_days(rows, 7, today=date(2026, 12, 9))
    assert [d["day"] for d in s][0] == "2026-12-03" and s[-1]["day"] == "2026-12-09"
    assert s[4]["answers"] == 10 and s[5]["answers"] == 0 and s[5]["p50_ms"] is None
    t = analytics.totals(s)
    assert t["answer_rate"] == 0.8 and t["cache_hit_rate"] == 0.5 and t["satisfaction"] == 0.75
    assert t["cost_usd"] == 0.0025
    assert analytics.totals(analytics.fill_days([], 7))["answer_rate"] is None


# ------------------------------------------------------------------------------------------- Lua (real Redis)
ARGS = shlex.split(os.environ.get("ONECHAT_TEST_REDIS_CLI", "-h localhost -p 6379"))


def _cli(*args: str) -> list[str]:
    out = subprocess.run(["redis-cli", *ARGS, *args], capture_output=True, text=True, timeout=10)
    if out.returncode != 0:
        raise RuntimeError(out.stderr)
    return out.stdout.split()


@pytest.fixture
def redis_cli():
    if not shutil.which("redis-cli"):
        pytest.skip("redis-cli not installed")
    try:
        if _cli("PING") != ["PONG"]:
            pytest.skip("redis not reachable")
    except Exception:
        pytest.skip("redis not reachable")
    return _cli


def test_concurrency_slots_cap_and_expire(redis_cli):
    from onechat.core.widgetlimits import ACQUIRE_LUA
    key = f"t:{{{uuid.uuid4()}}}:conc"

    def acquire(now, member, limit=2, lease=1000):
        return redis_cli("EVAL", ACQUIRE_LUA, "1", key, str(now), str(lease), str(limit), member) == ["1"]

    assert acquire(10_000, "a") and acquire(10_001, "b")
    assert not acquire(10_002, "c")                     # full
    redis_cli("ZREM", key, "a")
    assert acquire(10_003, "c")                         # released slot is reused
    assert not acquire(10_500, "d")
    assert acquire(11_200, "d")                         # b (10_001) and c are past the 1 s lease... b expired
    redis_cli("DEL", key)


def test_quota_counter_sets_expiry_once(redis_cli):
    from onechat.core.widgetlimits import QUOTA_LUA
    key = f"t:{{{uuid.uuid4()}}}:quota:202612"
    assert redis_cli("EVAL", QUOTA_LUA, "1", key, "100") == ["1"]
    assert redis_cli("EVAL", QUOTA_LUA, "1", key, "100") == ["2"]
    assert 0 < int(redis_cli("TTL", key)[0]) <= 100
    redis_cli("DEL", key)
