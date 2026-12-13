"""How Alembic migrations run their SQL (migrations/versions/*.py).

Each migration is one block of many SQL statements (onechat/db/schema_*.py), some containing ``%`` (for example
``format('ALTER TABLE %I …', t)``). SQLAlchemy normally hands the driver an empty parameter list; psycopg 3 then
treats every ``%`` as a placeholder and uses the extended protocol, which allows only one statement per call.
``no_parameters`` makes SQLAlchemy call ``cursor.execute(sql)`` with no parameters at all, so psycopg sends the
block unchanged with the simple query protocol: many statements, ``%`` left alone. Same result as running the file
with psql, which is how tests/sql applies these migrations.
"""
from __future__ import annotations


def run_sql(sql: str) -> None:
    from alembic import op
    op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})
