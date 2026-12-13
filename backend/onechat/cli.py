"""Command line: `python -m onechat.cli <command>` (installed as `onechat`).

  generate-secrets              print fresh values for every ONECHAT_* secret (paste into .env)
  create-platform-admin EMAIL   create the first platform admin (prompts for name and password)
  check-config                  validate settings and secrets without starting the server
  eval offline|run|calibrate    gold-set evaluation and gate calibration (see onechat/eval/cli.py)
  demo seed --tenant SLUG       load the Acme Cloud demo corpus into an approved workspace
  tokens-check --model NAME     compare the chunker's token estimate with the model's tokenizer
  bench offline|stack           cached answer path under concurrent load (see onechat/eval/cache_eval.py)
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import getpass
import os
import sys


def generate_secrets() -> None:
    from .core.crypto import LocalKeyProvider
    from .core.tokens import TokenService
    b64 = lambda: base64.b64encode(os.urandom(32)).decode()  # noqa: E731
    print(f"ONECHAT_KEKS={LocalKeyProvider.generate_env_value('local-1')}")
    print(f"ONECHAT_KEY_FINGERPRINT_PEPPER={b64()}")
    print(f"ONECHAT_JWT_SIGNING_KEYS={TokenService.generate_env_value('k1')}")
    print(f"ONECHAT_URL_SIGNING_KEY={b64()}")
    print(f"ONECHAT_IP_HASH_KEY={b64()}")
    for role in ("OWNER", "APP", "PLATFORM", "GATEWAY"):
        print(f"ONECHAT_DB_{role}_PASSWORD={base64.urlsafe_b64encode(os.urandom(18)).decode()}")
    print(f"POSTGRES_PASSWORD={base64.urlsafe_b64encode(os.urandom(18)).decode()}")


async def _create_admin(email_addr: str, full_name: str, password: str) -> None:
    from .core import passwords
    from .core.config import get_settings
    from .core.ids import uuid7
    from .db import queries as Q
    from .db.engine import Database
    from .services.auth import normalize_email
    s = get_settings()
    problem = passwords.check_policy(password)
    if problem:
        sys.exit(problem)
    db = Database(app_url=s.db_app_url, platform_url=s.db_platform_url, gateway_url=s.db_gateway_url, pool_size=1)
    try:
        async with db.platform() as tx:
            email_addr = normalize_email(email_addr)
            if await tx.one(Q.USER_BY_EMAIL, email=email_addr):
                sys.exit("A user with this email already exists.")
            await tx.run(Q.USER_INSERT, id=uuid7(), email=email_addr, password_hash=passwords.hash_password(password),
                         full_name=full_name, locale="en", is_platform_admin=True, verified=True)
        print(f"Platform admin {email_addr} created.")
    finally:
        await db.dispose()


def check_config() -> None:
    from .core.config import get_settings
    s = get_settings()
    s.require_secrets()
    from .core.crypto import LocalKeyProvider
    from .core.tokens import TokenService
    LocalKeyProvider.from_env_value(s.keks)
    TokenService.from_env_value(s.jwt_signing_keys)
    print(f"OK: env={s.env}, base_url={s.public_base_url}, console_origins={s.console_origin_list}")


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("eval", "demo", "tokens-check", "bench"):
        from .eval.cli import main as eval_main
        sys.exit(eval_main(argv))
    parser = argparse.ArgumentParser(prog="onechat")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("generate-secrets")
    p = sub.add_parser("create-platform-admin")
    p.add_argument("email")
    p.add_argument("--name", default=None)
    sub.add_parser("check-config")
    args = parser.parse_args(argv)
    if args.cmd == "generate-secrets":
        generate_secrets()
    elif args.cmd == "check-config":
        check_config()
    elif args.cmd == "create-platform-admin":
        name = args.name or input("Full name: ").strip()
        password = os.environ.get("ONECHAT_ADMIN_PASSWORD") or getpass.getpass("Password (min 10 characters): ")
        asyncio.run(_create_admin(args.email, name, password))


if __name__ == "__main__":
    main()
