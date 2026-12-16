from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .core.config import settings
from .core.db import SessionLocal, engine, get_session, init_db
from .core.errors import AppError, app_error_handler
from .routers import (
    assets,
    auth,
    batches,
    events,
    jobs,
    prompts,
    providers,
    references,
    users,
)
from .routers import text as text_router
from .services.seed import seed_admin

VERSION = "0.1.0"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    async with SessionLocal() as session:
        await seed_admin(session)
    yield
    await engine.dispose()


app = FastAPI(title="VideoTestPlatform", version=VERSION, lifespan=lifespan)
app.add_exception_handler(AppError, app_error_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(users.router, prefix="/api/users", tags=["users"])
app.include_router(providers.router, prefix="/api/providers", tags=["providers"])
app.include_router(providers.models_router, prefix="/api/models", tags=["models"])
app.include_router(batches.router, prefix="/api/batches", tags=["batches"])
app.include_router(jobs.router, prefix="/api/jobs", tags=["jobs"])
app.include_router(assets.router, prefix="/api/assets", tags=["assets"])
app.include_router(events.router, prefix="/api/events", tags=["events"])
app.include_router(references.router, prefix="/api/references", tags=["references"])
app.include_router(prompts.router, prefix="/api/prompts", tags=["prompts"])
app.include_router(text_router.router, prefix="/api/text", tags=["text"])
app.include_router(references.public_router, prefix="/api/public/refs", tags=["references"])


@app.get("/api/health")
async def health(session: AsyncSession = Depends(get_session)) -> dict:
    await session.execute(text("SELECT 1"))
    return {"status": "ok", "version": VERSION, "env": settings.app_env}
