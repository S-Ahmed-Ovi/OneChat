#!/usr/bin/env python3
"""Static security checks for OneChat. Run: python3 scripts/security_scan.py [--root .]   (exit 1 on findings)

Checks (each finding names file:line and the rule):
  exc-to-client    str(exc)/repr(exc)/f"{exc}" of a caught exception reaching a client (raise, return, yield, response)
  raw-sql          stmt(...) SQL that is not a plain string literal (no f-strings or concatenation in queries)
  dangerous-call   eval/exec/pickle.loads/yaml.load without SafeLoader/subprocess shell=True/verify=False
  html-sink        innerHTML/outerHTML/insertAdjacentHTML/document.write/dangerouslySetInnerHTML/new Function in front-end code
  secret           something that looks like a real API key or private key in a tracked text file
  published-port   a docker-compose service other than caddy publishing a port on all interfaces
  root-container   a Dockerfile final stage without a USER line (caddy's official image excepted)
raw-sql accepts f-strings that only splice UPPER_CASE module constants (shared column lists), never values.
A line can opt out of exc-to-client with the comment "# security: user-facing" when the exception message was
written for end users (for example a parser's "This PDF is password-protected").
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

SKIP_DIRS = {"node_modules", "dist", ".git", "__pycache__", ".pytest_cache", ".ruff_cache", "screens"}
SECRET_RX = [
    ("openai-style key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{24,}")),
    ("aws access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("groq key", re.compile(r"\bgsk_[A-Za-z0-9]{40,}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----")),
]
SECRET_ALLOW = re.compile(r"sk-test-|sk-ant-[x.]+|example|placeholder|redacted|fake|dummy", re.I)
HTML_SINKS = re.compile(r"\.(innerHTML|outerHTML)\s*=|insertAdjacentHTML\(|document\.write\(|dangerouslySetInnerHTML|new Function\(")
CLIENT_CALLS = {"AppError", "ValidationFailed", "NotFound", "Forbidden", "Conflict", "Unauthenticated", "HTTPException",
                "JSONResponse", "PlainTextResponse", "RateLimited"}


def files(root: Path, suffixes: tuple[str, ...]):
    for p in root.rglob("*"):
        if p.is_file() and p.suffix in suffixes and not (set(p.relative_to(root).parts) & SKIP_DIRS):
            yield p


class ExcVisitor(ast.NodeVisitor):
    def __init__(self, path: Path, lines: list[str], out: list[str]):
        self.path, self.lines, self.out, self.caught = path, lines, out, []

    def visit_ExceptHandler(self, node: ast.ExceptHandler):
        self.caught.append(node.name)
        self.generic_visit(node)
        self.caught.pop()

    def _uses_exc(self, node: ast.AST) -> bool:
        names = {n for n in self.caught if n}
        if not names:
            return False
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in ("str", "repr") and sub.args \
                    and isinstance(sub.args[0], ast.Name) and sub.args[0].id in names:
                return True
            if isinstance(sub, ast.FormattedValue) and isinstance(sub.value, ast.Name) and sub.value.id in names:
                return True
            if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id in names and sub.attr == "args":
                return True
        return False

    def _flag(self, node: ast.AST, what: str):
        line = self.lines[node.lineno - 1] if node.lineno - 1 < len(self.lines) else ""
        if "security: user-facing" in line:
            return
        self.out.append(f"{self.path}:{node.lineno}: exc-to-client: caught exception text in {what}")

    def visit_Raise(self, node: ast.Raise):
        if node.exc is not None and self._uses_exc(node.exc):
            self._flag(node, "raise")
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return):
        if node.value is not None and self._uses_exc(node.value):
            self._flag(node, "return")
        self.generic_visit(node)

    def visit_Yield(self, node: ast.Yield):
        if node.value is not None and self._uses_exc(node.value):
            self._flag(node, "yield")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
        if name in CLIENT_CALLS and any(self._uses_exc(a) for a in [*node.args, *(k.value for k in node.keywords)]):
            self._flag(node, name)
        self.generic_visit(node)


def _static_sql(node: ast.AST) -> bool:
    """A literal, or an f-string whose only substitutions are module constants such as {USER_COLS}."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return True
    if isinstance(node, ast.JoinedStr):
        return all(isinstance(v, ast.Constant) or (isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name)
                                                   and v.value.id.isupper()) for v in node.values)
    return False


def scan_python(root: Path, out: list[str]) -> None:
    for p in files(root / "backend" / "onechat", (".py",)):
        text = p.read_text(encoding="utf-8")
        tree = ast.parse(text)
        lines = text.splitlines()
        rel = p.relative_to(root)
        if "/api/" in str(p) or "/services/" in str(p) or "/rag/" in str(p) or "/ingest/" in str(p) or "/cache/" in str(p):
            ExcVisitor(rel, lines, out).visit(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
                if name == "stmt" and len(node.args) >= 3 and not _static_sql(node.args[2]):
                    out.append(f"{rel}:{node.lineno}: raw-sql: stmt() SQL must be a literal (or built only from UPPER_CASE constants)")
                if name in ("eval", "exec") and isinstance(fn, ast.Name):
                    out.append(f"{rel}:{node.lineno}: dangerous-call: {name}()")
                if name == "loads" and isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "pickle":
                    out.append(f"{rel}:{node.lineno}: dangerous-call: pickle.loads")
                if name == "load" and isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "yaml" \
                        and not any(k.arg == "Loader" and "Safe" in ast.unparse(k.value) for k in node.keywords):
                    out.append(f"{rel}:{node.lineno}: dangerous-call: yaml.load without SafeLoader")
                for k in node.keywords:
                    if k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True:
                        out.append(f"{rel}:{node.lineno}: dangerous-call: shell=True")
                    if k.arg == "verify" and isinstance(k.value, ast.Constant) and k.value.value is False:
                        out.append(f"{rel}:{node.lineno}: dangerous-call: verify=False")


def scan_frontend(root: Path, out: list[str]) -> None:
    for base in (root / "frontend" / "src", root / "frontend" / "site"):
        for p in files(base, (".ts", ".tsx", ".js", ".mjs")):
            lines = p.read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines, 1):
                # A sink may be kept only with "security: fixed-strings" on the line above: it then writes nothing
                # but the code's own constant text (never user input or network data).
                if HTML_SINKS.search(line) and not (i > 1 and "security: fixed-strings" in lines[i - 2]):
                    out.append(f"{p.relative_to(root)}:{i}: html-sink: {line.strip()[:80]}")


def scan_secrets(root: Path, out: list[str]) -> None:
    for p in files(root, (".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".yml", ".yaml", ".md", ".sh", ".env", ".example", ".toml", ".txt", ".html")):
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            for label, rx in SECRET_RX:
                m = rx.search(line)
                if m and not SECRET_ALLOW.search(line):
                    out.append(f"{p.relative_to(root)}:{i}: secret: looks like a {label}")


def scan_infra(root: Path, out: list[str]) -> None:
    try:
        import yaml
    except ImportError:
        out.append("infra: PyYAML missing, compose check skipped")
        return
    compose = yaml.safe_load((root / "infra" / "docker-compose.yml").read_text())
    for name, svc in compose["services"].items():
        for port in svc.get("ports", []) or []:
            if name != "caddy" and not str(port).startswith("127.0.0.1:"):
                out.append(f"infra/docker-compose.yml: published-port: {name} publishes {port} on all interfaces")
    for df in [*root.joinpath("backend").glob("Dockerfile*"), *root.joinpath("infra").glob("Dockerfile*")]:
        stages = re.split(r"(?im)^FROM\s", df.read_text())
        final = stages[-1]
        if "caddy:" in final.splitlines()[0]:
            continue
        if not re.search(r"(?im)^USER\s+(?!root)", final):
            out.append(f"{df.relative_to(root)}: root-container: final stage has no non-root USER")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    root = Path(ap.parse_args().root).resolve()
    out: list[str] = []
    scan_python(root, out)
    scan_frontend(root, out)
    scan_secrets(root, out)
    scan_infra(root, out)
    if out:
        print("security scan: FAIL")
        print("\n".join(sorted(set(out))))
        return 1
    print("security scan: PASS (exc-to-client, raw-sql, dangerous-call, html-sink, secret, published-port, root-container)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
