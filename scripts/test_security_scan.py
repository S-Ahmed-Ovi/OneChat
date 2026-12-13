"""Tests for scripts/security_scan.py: each rule fires on a planted problem. Run: python -m pytest scripts/test_security_scan.py"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

SCAN = Path(__file__).resolve().parent / "security_scan.py"


def _repo(tmp: Path, py: str = "", ts: str = "", extra: dict[str, str] | None = None) -> Path:
    (tmp / "backend/onechat/api").mkdir(parents=True)
    (tmp / "frontend/src").mkdir(parents=True)
    (tmp / "infra").mkdir()
    (tmp / "backend/onechat/api/r.py").write_text(textwrap.dedent(py))
    (tmp / "frontend/src/a.ts").write_text(ts)
    (tmp / "infra/docker-compose.yml").write_text("services:\n  caddy: {ports: ['80:80']}\n  grafana: {ports: ['127.0.0.1:3000:3000']}\n")
    (tmp / "backend/Dockerfile").write_text("FROM python:3.12-slim\nUSER app\n")
    for name, body in (extra or {}).items():
        (tmp / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp / name).write_text(body)
    return tmp


def _scan(root: Path) -> tuple[int, str]:
    p = subprocess.run([sys.executable, str(SCAN), "--root", str(root)], capture_output=True, text=True)
    return p.returncode, p.stdout


def test_clean_repo_passes(tmp_path):
    code, out = _scan(_repo(tmp_path, py="def f():\n    return 1\n", ts="el.textContent = x;\n"))
    assert code == 0, out


def test_each_rule_fires(tmp_path):
    py = '''
    import subprocess, yaml
    X = "id"
    A = stmt("a", APP, f"SELECT {X} FROM t")          # allowed: constant splice
    B = stmt("b", APP, f"SELECT * FROM t WHERE id = {user_id}")
    def h():
        try:
            pass
        except ValueError as exc:
            raise AppError(str(exc))
        except KeyError as err:
            return {"error": f"bad {err}"}
        subprocess.run("ls", shell=True)
        yaml.load("a: 1")
        eval("1")
    '''
    extra = {"infra/docker-compose.yml": "services:\n  caddy: {ports: ['80:80']}\n  redis: {ports: ['6379:6379']}\n",
             "notes.md": "key sk-proj-" + "A" * 30 + "\n", "backend/Dockerfile": "FROM python:3.12-slim\nRUN true\n"}
    code, out = _scan(_repo(tmp_path, py=py, ts="node.innerHTML = answer;\n", extra=extra))
    assert code == 1
    for rule in ("raw-sql", "exc-to-client", "dangerous-call: shell=True", "dangerous-call: yaml.load", "dangerous-call: eval",
                 "html-sink", "secret", "published-port: redis", "root-container"):
        assert rule in out, rule
    assert out.count("raw-sql") == 1          # the constant splice is not flagged
    assert "r.py:10" in out and "r.py:12" in out


def test_user_facing_opt_out(tmp_path):
    py = '''
    def h(v):
        try:
            pass
        except ValueError as exc:
            raise ValidationFailed(f"{v}: {exc}")  # security: user-facing
    '''
    code, out = _scan(_repo(tmp_path, py=py))
    assert code == 0, out


def test_landing_site_is_scanned_and_fixed_strings_opt_out(tmp_path):
    root = _repo(tmp_path, extra={"frontend/site/s.js": "el.innerHTML = data;\n"})
    code, out = _scan(root)
    assert code == 1 and "frontend/site/s.js:1: html-sink" in out
    (root / "frontend/site/s.js").write_text("// security: fixed-strings\nel.innerHTML = t(key);\n")
    code, out = _scan(root)
    assert code == 0, out
