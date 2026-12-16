"""测试公共夹具。

settings 在 import 时就读取环境变量，所以必须在导入 app 之前把数据库、数据目录
指到临时目录，避免碰到开发库和本机 .env 里的真实配置。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="vtp-test-"))

os.environ.update(
    {
        "APP_ENV": "test",
        "APP_SECRET": "test-secret-0123456789abcdef0123456789",  # gitleaks:allow
        "DATABASE_URL": f"sqlite+aiosqlite:///{(_TMP / 'test.db').as_posix()}",
        "DATA_DIR": str(_TMP / "data"),
        "ADMIN_INIT_PASSWORD": "admin-pass-123",
        "PUBLIC_BASE_URL": "",
        "BAIDU_VOD_TOKEN": "",
        "POLL_INTERVALS": "0",
    }
)

import httpx  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.db import SessionLocal, engine, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.orm import Base, User  # noqa: E402
from app.routers import auth as auth_router  # noqa: E402
from app.services.seed import seed_admin  # noqa: E402

ADMIN_PASSWORD = "admin-pass-123"
HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(autouse=True)
async def db() -> AsyncIterator[None]:
    """每个测试一个干净的库，只带种子管理员。"""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await init_db()
    async with SessionLocal() as session:
        await seed_admin(session)
    auth_router._failures.clear()
    auth_router._locked.clear()
    yield


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as s:
        yield s


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def login(client: httpx.AsyncClient, username: str, password: str) -> httpx.Response:
    return await client.post("/api/auth/login", json={"username": username, "password": password})


@pytest.fixture
async def admin_client(client: httpx.AsyncClient) -> httpx.AsyncClient:
    resp = await login(client, "admin", ADMIN_PASSWORD)
    assert resp.status_code == 200, resp.text
    return client


@pytest.fixture
async def admin(session: AsyncSession) -> User:
    from sqlalchemy import select

    user = await session.scalar(select(User).where(User.username == "admin"))
    assert user is not None
    return user


@pytest.fixture(scope="session")
def sample_video() -> bytes:
    """用 ffmpeg 现生成一段 2 秒 320x180 的测试视频。"""
    if not HAS_FFMPEG:
        pytest.skip("本机没有 ffmpeg / ffprobe")
    out = _TMP / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x180:rate=24",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],
        check=True,
        timeout=60,
    )
    return out.read_bytes()
