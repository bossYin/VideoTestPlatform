from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ..models.orm import Base
from .config import settings

_is_sqlite = settings.database_url.startswith("sqlite")

engine = create_async_engine(
    settings.database_url,
    echo=False,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
)

SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


if _is_sqlite:

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragma(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


# 轻量迁移：SQLite 已有库缺列时自动补齐（表, 列, 类型, 可选索引语句）
_SQLITE_COLUMNS = [
    (
        "assets",
        "phash",
        "VARCHAR(32)",
        "CREATE INDEX IF NOT EXISTS ix_assets_phash ON assets (phash)",
    ),
    (
        "provider_models",
        "canonical_model",
        "VARCHAR(64)",
        "CREATE INDEX IF NOT EXISTS ix_provider_models_canonical_model "
        "ON provider_models (canonical_model)",
    ),
    ("jobs", "refs_json", "JSON", None),
    ("jobs", "generated_at", "DATETIME", None),
    ("jobs", "idem_key", "VARCHAR(64)", None),
    ("provider_models", "input_mode", "VARCHAR(16) DEFAULT 'any'", None),
]


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if _is_sqlite:
            for table, column, ddl_type, index_sql in _SQLITE_COLUMNS:
                rows = (await conn.exec_driver_sql(f"PRAGMA table_info({table})")).fetchall()
                if column not in {row[1] for row in rows}:
                    await conn.exec_driver_sql(
                        f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"
                    )
                    if index_sql:
                        await conn.exec_driver_sql(index_sql)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
