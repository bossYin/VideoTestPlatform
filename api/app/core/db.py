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
    ("prompts", "refs_json", "JSON", None),
    ("prompts", "ratio", "VARCHAR(16)", None),
    ("prompts", "duration", "INTEGER", None),
    ("prompts", "resolution", "VARCHAR(16)", None),
    ("jobs", "generated_at", "DATETIME", None),
    ("jobs", "idem_key", "VARCHAR(64)", None),
    ("provider_models", "input_mode", "VARCHAR(16) DEFAULT 'any'", None),
    # 文本模型测评（docs/11 · 11.7）
    (
        "provider_models",
        "modality",
        "VARCHAR(8) NOT NULL DEFAULT 'video'",
        "CREATE INDEX IF NOT EXISTS ix_provider_models_modality ON provider_models (modality)",
    ),
    ("provider_models", "is_reference", "BOOLEAN NOT NULL DEFAULT 0", None),
    ("provider_models", "reference_tier", "VARCHAR(1)", None),
    ("provider_models", "context_window", "INTEGER", None),
    ("provider_models", "supports_tools", "BOOLEAN NOT NULL DEFAULT 1", None),
    ("provider_models", "supports_reasoning", "BOOLEAN NOT NULL DEFAULT 0", None),
    ("provider_models", "reasoning_effort", "VARCHAR(16)", None),
    ("provider_models", "reasoning_budget", "INTEGER", None),
    ("provider_models", "price_input", "FLOAT NOT NULL DEFAULT 0", None),
    ("provider_models", "price_output", "FLOAT NOT NULL DEFAULT 0", None),
    ("batches", "suite_id", "VARCHAR(64)", None),
    ("batches", "suite_version", "VARCHAR(16)", None),
    ("batches", "tier", "VARCHAR(16)", None),
    (
        "batches",
        "modality",
        "VARCHAR(8) NOT NULL DEFAULT 'video'",
        "CREATE INDEX IF NOT EXISTS ix_batches_modality ON batches (modality)",
    ),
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
            # 榜单成绩里存的标准模型名和模型当前的保持一致（改名前存的旧成绩会按旧名分组）
            await conn.exec_driver_sql(
                "UPDATE text_scores SET canonical_model = ("
                " SELECT TRIM(COALESCE(NULLIF(m.canonical_model, ''), m.upstream_model))"
                " FROM provider_models m WHERE m.id = text_scores.provider_model_id)"
                " WHERE canonical_model IS NOT ("
                " SELECT TRIM(COALESCE(NULLIF(m.canonical_model, ''), m.upstream_model))"
                " FROM provider_models m WHERE m.id = text_scores.provider_model_id)"
            )


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
