from __future__ import annotations

import secrets

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..core.security import hash_password
from ..models.orm import User


async def seed_admin(session: AsyncSession) -> None:
    count = await session.scalar(select(func.count()).select_from(User))
    if count:
        return

    password = settings.admin_init_password or secrets.token_urlsafe(9)
    admin = User(
        username="admin",
        password_hash=hash_password(password),
        display_name="管理员",
        role="admin",
        must_change_password=True,
    )
    session.add(admin)
    await session.commit()

    print("=" * 56, flush=True)
    print("  首次启动，已创建管理员账号", flush=True)
    print("  用户名: admin", flush=True)
    print(f"  密码:   {password}", flush=True)
    print("  登录后请立即修改密码", flush=True)
    print("=" * 56, flush=True)
