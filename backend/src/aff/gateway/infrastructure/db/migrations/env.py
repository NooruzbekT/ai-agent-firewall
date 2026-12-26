from __future__ import annotations

import os
from typing import Any

from alembic import context
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool

from aff.gateway.infrastructure.db.migrate import sync_url
from aff.gateway.infrastructure.db.models import Base

DEFAULT_URL = "sqlite:///data/gateway.db"


def _url() -> str:
    url = context.config.get_main_option("sqlalchemy.url")
    if url:
        return url
    return sync_url(os.environ.get("GATEWAY_DATABASE_URL") or DEFAULT_URL)


def _manual_transactions(dbapi_connection: Any, _record: Any) -> None:
    # sqlite3 не открывает транзакцию перед DDL: без явного BEGIN прерванная миграция
    # оставляет схему перестроенной наполовину.
    dbapi_connection.isolation_level = None


def _begin(conn: Connection) -> None:
    conn.exec_driver_sql("BEGIN")


def run_migrations() -> None:
    engine = create_engine(_url(), poolclass=NullPool)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _manual_transactions)
        event.listen(engine, "begin", _begin)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,
            transactional_ddl=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run_migrations()
