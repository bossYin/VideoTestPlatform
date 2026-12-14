from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from .core.db import get_session
from .core.errors import AppError
from .core.security import decode_token
from .core.config import settings
from .models.orm import User


async def get_current_user(
    request: Request, session: AsyncSession = Depends(get_session)
) -> User:
    token = request.cookies.get(settings.session_cookie)
    if not token:
        raise AppError("AUTH_REQUIRED", "请先登录", 401)
    user_id = decode_token(token)
    if user_id is None:
        raise AppError("AUTH_REQUIRED", "登录已过期，请重新登录", 401)
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError("AUTH_REQUIRED", "账号不可用", 401)
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise AppError("FORBIDDEN", "需要管理员权限", 403)
    return user