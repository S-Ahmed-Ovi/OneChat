#!/usr/bin/env python3
"""Generate docs/api.md from the FastAPI routers (static parse, no imports), so the reference cannot drift.

    python3 scripts/gen_api_reference.py           # rewrite docs/api.md
    python3 scripts/gen_api_reference.py --check   # exit 1 if docs/api.md is out of date (CI)

For each route: method, full path, who may call it (from the Depends(...) guards) and the first line of its docstring.
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTERS = ROOT / "backend" / "onechat" / "api" / "routers"
APP = ROOT / "backend" / "onechat" / "api" / "app.py"
OUT = ROOT / "docs" / "api.md"
GUARDS = {  # most specific first
    "platform_admin": "platform admin", "active_tenant_admin": "workspace admin (approved workspace)",
    "tenant_admin": "workspace admin", "tenant_access": "workspace member", "current_caller": "signed in",
}
TITLES = {"auth": "Accounts and sign-in", "tenant": "Workspace", "knowledge": "Knowledge, assistant style and playground",
          "ingest": "Documents and websites", "console": "Settings, branding and analytics", "widget": "Website widget (public)",
          "platform": "Platform administration", "system": "System"}
ORDER = ["auth", "tenant", "ingest", "knowledge", "console", "widget", "platform", "system"]


def include_prefixes() -> dict[str, str]:
    tree = ast.parse(APP.read_text())
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "include_router":
            mod = node.args[0].value.id if isinstance(node.args[0], ast.Attribute) else ""
            prefix = next((k.value.value for k in node.keywords if k.arg == "prefix"), "")
            out[mod] = prefix
    return out


def guards_in(node: ast.AST) -> set[str]:
    found = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and getattr(sub.func, "id", "") == "Depends" and sub.args:
            name = sub.args[0].id if isinstance(sub.args[0], ast.Name) else getattr(sub.args[0], "attr", "")
            if name in GUARDS:
                found.add(name)
    return found


def who(names: set[str], module: str, path: str) -> str:
    for g in GUARDS:
        if g in names:
            return GUARDS[g]
    if module == "widget":
        return "public key + allowed Origin" if path.endswith(("/config", "/session")) else "widget token + Origin"
    return "public"


def routes() -> dict[str, list[tuple[str, str, str, str]]]:
    prefixes = include_prefixes()
    out: dict[str, list] = {}
    for f in sorted(ROUTERS.glob("*.py")):
        if f.name.startswith("_"):
            continue
        tree = ast.parse(f.read_text())
        module = f.stem
        prefix, router_guards = "", set()
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "router" for t in node.targets) and isinstance(node.value, ast.Call):
                prefix = next((k.value.value for k in node.value.keywords if k.arg == "prefix"), "")
                router_guards = guards_in(node.value)
        rows = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and getattr(dec.func.value, "id", "") == "router"):
                    continue
                method = dec.func.attr.upper()
                if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                    continue
                if any(k.arg == "include_in_schema" and isinstance(k.value, ast.Constant) and k.value.value is False for k in dec.keywords) \
                        and node.name != "prometheus_metrics":
                    continue
                path = prefixes.get(module, "") + prefix + dec.args[0].value
                doc = (ast.get_docstring(node) or "").strip().split("\n\n")[0].replace("\n", " ")
                rows.append((method, path, who(guards_in(node) | guards_in(dec) | router_guards, module, path), doc))
        out[module] = rows
    return out


def render() -> str:
    lines = ["# OneChat API reference", "",
             "Generated from the routers by `scripts/gen_api_reference.py`; CI fails if this file is out of date. "
             "Request and response schemas are in the live OpenAPI document at `/v1/docs` (`/v1/openapi.json`). "
             "Errors always use the envelope `{\"error\": {\"code\", \"message\", \"request_id\", \"details\"}}`.", ""]
    data = routes()
    total = 0
    for module in [m for m in ORDER if m in data] + sorted(set(data) - set(ORDER)):
        rows = data[module]
        if not rows:
            continue
        total += len(rows)
        lines += [f"## {TITLES.get(module, module)}", "", "| Method | Path | Who | What |", "|---|---|---|---|"]
        lines += [f"| {m} | `{p}` | {w} | {d.replace('|', '\\|')} |" for m, p, w, d in rows]
        lines.append("")
    lines.insert(2, f"{total} routes.")
    lines.insert(3, "")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    text = render()
    if ap.parse_args().check:
        if not OUT.exists() or OUT.read_text() != text:
            print("docs/api.md is out of date: run python3 scripts/gen_api_reference.py", file=sys.stderr)
            return 1
        print("api reference: up to date")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
