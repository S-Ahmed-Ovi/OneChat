"""Skip the API suite (with a clear reason) when the backend dependencies are not installed."""
import importlib.util

_NEEDED = ("fastapi", "httpx", "asyncpg", "redis", "pytest_asyncio", "sqlalchemy", "alembic")
_missing = [m for m in _NEEDED if importlib.util.find_spec(m) is None]
collect_ignore = ["api"] if _missing else []


def pytest_report_header(config):
    if _missing:
        return f"tests/api skipped: missing {', '.join(_missing)} (run: pip install -e '.[dev]')"
