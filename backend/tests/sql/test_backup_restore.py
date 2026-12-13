"""End-to-end test of scripts/backup.sh and scripts/restore.sh against a real PostgreSQL.

Docker is replaced by a small shim: `docker compose … exec -T postgres …` runs the real pg_dump / pg_restore / psql
against a scratch database, `api` and `opensearch` file commands run on temporary directories, and the OpenSearch
REST calls get canned answers. Everything else in the scripts (manifest, checksums, age encryption, retention,
metrics file, revision check) runs for real.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import textwrap
import uuid
from pathlib import Path

import pytest

from .conftest import BASE_DSN, Pg, migrate_up

ROOT = Path(__file__).resolve().parents[3]

SHIM = r'''#!/usr/bin/env python3
import os, re, subprocess, sys
args = sys.argv[1:]
assert args[0] == "compose", args
args = args[1:]
while args and args[0] in ("-f", "--env-file"):
    args = args[2:]
verb = args[0]
if verb in ("stop", "up"):
    sys.exit(0)
if verb == "run":            # restore: "run --rm --no-deps -T --entrypoint sh api -c CMD"
    i = args.index("--entrypoint")
    service, rest = args[i + 2], args[i + 3:]
    cmd = [args[i + 1], *rest]
elif verb == "exec":
    rest = [a for a in args[1:] if a != "-T"]
    service, cmd = rest[0], rest[1:]
else:
    sys.exit(f"shim: unsupported {verb}")
data, osdir, db = os.environ["SHIM_DATA"], os.environ["SHIM_OS"], os.environ["SHIM_DB"]
fix = lambda s: s.replace("/usr/share/opensearch", osdir).replace("/data", data)
if service == "postgres":
    cmd = [("-d" if a == "-d" else a) for a in cmd]
    cmd = [db if (j > 0 and cmd[j - 1] == "-d" and a == "onechat") else a for j, a in enumerate(cmd)]
    os.execvp(cmd[0], cmd)
if service == "api":
    if cmd[0] == "python":
        sys.exit(0)                       # readiness check
    os.execvp(cmd[0], [fix(a) for a in cmd])
if service == "opensearch":
    if cmd[0] == "curl":
        url = next(a for a in cmd if "localhost:9200" in a)
        if "_cat/snapshots" in url:
            print("\n".join(os.listdir(osdir + "/snapshots")) if os.path.isdir(osdir + "/snapshots") else "")
        elif "_restore" in url:
            print('{"snapshot":{"shards":{"total":2,"failed":0,"successful":2}}}')
        elif "/_snapshot/onechat/" in url and "-XPUT" in cmd:
            name = url.rsplit("/", 1)[1].split("?")[0]
            os.makedirs(f"{osdir}/snapshots/{name}", exist_ok=True)
            open(f"{osdir}/snapshots/{name}/index-0", "w").write("snapshot " + name)
            print('{"snapshot":{"state":"SUCCESS"}}')
        else:
            print('{"acknowledged":true}')
        sys.exit(0)
    os.execvp(cmd[0], [fix(a) for a in cmd])
if service == "redis":
    if cmd[0] == "redis-cli":
        print("OK"); sys.exit(0)
    sys.stdout.buffer.write(open(fix(cmd[1]), "rb").read()); sys.exit(0)
sys.exit(f"shim: unsupported service {service}")
'''


def _run(cmd, env, stdin=None):
    return subprocess.run(cmd, env=env, input=stdin, capture_output=True, text=True, timeout=120)


@pytest.fixture
def setup(admin: Pg, tmp_path: Path):
    for tool in ("pg_dump", "pg_restore", "age", "age-keygen", "sha256sum"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} not installed")
    name = "onechat_backup_" + uuid.uuid4().hex[:8]
    admin.run(f"CREATE DATABASE {name};")
    pg = Pg(f"{BASE_DSN} dbname={name}")
    migrate_up(pg)
    pg.run("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY); INSERT INTO alembic_version VALUES ('0006_analytics');")
    pg.run("""INSERT INTO users (id, email, password_hash, full_name)
              VALUES ('11111111-1111-1111-1111-111111111111', 'owner@acme.example', 'x', 'Owner');""")
    data, osdir = tmp_path / "data", tmp_path / "os"
    (data / "files" / "tenants" / "t1").mkdir(parents=True)
    (data / "public" / "brand").mkdir(parents=True)
    (data / "files" / "tenants" / "t1" / "refunds.pdf").write_bytes(b"%PDF-1.7 refunds")
    (data / "public" / "brand" / "logo.png").write_bytes(b"\x89PNG logo")
    (data / "dump.rdb").write_bytes(b"REDIS0011")
    osdir.mkdir()
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    (shim_dir / "docker").write_text(SHIM)
    (shim_dir / "docker").chmod(0o755)
    key = tmp_path / "age.key"
    subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
    recipient = next(line.split(": ")[1] for line in key.read_text().splitlines() if line.startswith("# public key"))
    env_file = tmp_path / "env"
    env_file.write_text(textwrap.dedent(f"""\
        ONECHAT_KEKS=k1:secret-key-material
        ONECHAT_BACKUP_DIR={tmp_path / 'backups'}
        ONECHAT_BACKUP_KEEP_DAYS=14
        ONECHAT_BACKUP_AGE_RECIPIENT={recipient}
        ONECHAT_BACKUP_METRICS_DIR={tmp_path / 'textfile'}
        """))
    dsn = dict(p.split("=", 1) for p in BASE_DSN.split() if "=" in p)
    server_major = int(admin.scalar("SHOW server_version_num")) // 10000
    pgbin = next((d for d in (f"/usr/lib/postgresql/{server_major}/bin",) if Path(d).is_dir()), "")
    dump = shutil.which("pg_dump", path=f"{pgbin}:{os.environ['PATH']}" if pgbin else None)
    client_major = int(subprocess.run([dump, "--version"], capture_output=True, text=True).stdout.split()[-1].split(".")[0])
    if client_major < server_major:
        pytest.skip(f"pg_dump {client_major} cannot dump a PostgreSQL {server_major} server")
    env = {**os.environ, "PATH": f"{shim_dir}:{pgbin + ':' if pgbin else ''}{os.environ['PATH']}", "SHIM_DATA": str(data),
           "SHIM_OS": str(osdir), "SHIM_DB": name, "PGHOST": dsn.get("host", ""), "PGPORT": dsn.get("port", "5432"),
           "PGPASSWORD": dsn.get("password", ""), "ONECHAT_ENV_FILE": str(env_file), "ONECHAT_COMPOSE": "docker compose"}
    yield {"pg": pg, "env": env, "data": data, "os": osdir, "key": key, "tmp": tmp_path}
    admin.run(f"DROP DATABASE IF EXISTS {name} WITH (FORCE);")


def test_backup_then_restore_round_trip(setup):
    env, pg, data = setup["env"], setup["pg"], setup["data"]
    r = _run(["bash", str(ROOT / "scripts" / "backup.sh")], env)
    assert r.returncode == 0, r.stderr
    archive = Path(r.stdout.strip().splitlines()[-1])
    assert archive.name.endswith(".tar.age") and archive.exists()
    prom = (setup["tmp"] / "textfile" / "onechat_backup.prom").read_text()
    assert "onechat_backup_last_success_timestamp_seconds" in prom

    # the archive is encrypted: without the key nothing is readable, and it carries the env (KEKs)
    assert b"secret-key-material" not in archive.read_bytes()
    listing = subprocess.run(f"age -d -i {setup['key']} {archive} | tar -tf -", shell=True, capture_output=True, text=True)
    assert {"./postgres.dump", "./files.tar.gz", "./opensearch.tar.gz", "./redis.rdb", "./env", "./manifest.json"} <= set(listing.stdout.split())

    # damage everything, then restore
    pg.run("DELETE FROM users; INSERT INTO users (id, email, password_hash, full_name) VALUES (gen_random_uuid(), 'intruder@x.example', 'x', 'X');")
    shutil.rmtree(data / "files")
    (data / "files").mkdir()
    r = _run(["bash", str(ROOT / "scripts" / "restore.sh"), str(archive), "--yes", "--identity", str(setup["key"]), "--skip-redis"], env)
    assert r.returncode == 0, r.stderr
    assert pg.run("SELECT email FROM users ORDER BY email") == [["owner@acme.example"]]
    assert (data / "files" / "tenants" / "t1" / "refunds.pdf").read_bytes() == b"%PDF-1.7 refunds"
    assert (data / "public" / "brand" / "logo.png").exists()
    assert any((setup["os"] / "snapshots").iterdir())


def test_restore_refuses_a_tampered_archive(setup):
    env = {**setup["env"], "ONECHAT_BACKUP_AGE_RECIPIENT": ""}
    env_file = Path(env["ONECHAT_ENV_FILE"])
    env_file.write_text("\n".join(line for line in env_file.read_text().splitlines() if "AGE_RECIPIENT" not in line) + "\n")
    r = _run(["bash", str(ROOT / "scripts" / "backup.sh")], env)
    assert r.returncode == 0, r.stderr
    assert "NOT included" in r.stderr                      # unencrypted archives never contain the secrets
    archive = Path(r.stdout.strip().splitlines()[-1])
    work = setup["tmp"] / "tamper"
    work.mkdir()
    subprocess.run(["tar", "-C", str(work), "-xf", str(archive)], check=True)
    assert not (work / "env").exists()
    (work / "redis.rdb").write_bytes(b"tampered")
    bad = setup["tmp"] / "bad.tar"
    subprocess.run(["tar", "-C", str(work), "-cf", str(bad), "."], check=True)
    r = _run(["bash", str(ROOT / "scripts" / "restore.sh"), str(bad), "--yes", "--skip-redis"], env)
    assert r.returncode != 0 and "checksum mismatch for redis.rdb" in r.stderr
    assert setup["pg"].run("SELECT count(*) FROM users") == [["1"]]     # nothing was touched


def test_backup_fails_loudly_and_keeps_no_partial_archive(setup):
    env = {**setup["env"], "SHIM_DB": "no_such_database"}
    r = _run(["bash", str(ROOT / "scripts" / "backup.sh")], env)
    assert r.returncode != 0 and "FAILED" in r.stderr
    backups = setup["tmp"] / "backups"
    assert not list(backups.glob("onechat-*")) and not list(backups.glob(".*partial"))
