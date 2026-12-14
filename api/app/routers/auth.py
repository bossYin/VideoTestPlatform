from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..core.db import get_session
from ..core.errors import AppError
from ..core.security import (
    create_token,
    hash_password,
    needs_rehash,
    verify_password,
)
from ..deps import get_current_user
from ..models.orm import AuditLog, User
from ..schemas.auth import LoginIn, PasswordChangeIn, UserOut

router = APIRouter()

MAX_FAILS = 5
WINDOW = timedelta(minutes=5)
LOCK_TIME = timedelta(minutes=10)

_failures: dict[str, deque[datetime]] = {}
_locked: dict[str, datetime] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}:{username.lower()}"


def _check_locked(key: str) -> None:
    until = _locked.get(key)
    if until is None:
        return
    if until > _now():
        raise AppError("ACCOUNT_LOCKED", "登录失败次数过多，请 10 分钟后再试", 423)
    _locked.pop(key, None)


def _record_failure(key: str) -> None:
    now = _now()
    queue = _failures.setdefault(key, deque())
    queue.append(now)
    while queue and now - queue[0] > WINDOW:
        queue.popleft()
    if len(queue) >= MAX_FAILS:
        _locked[key] = now + LOCK_TIME
        queue.clear()


def _clear_failures(key: str) -> None:
    _failures.pop(key, None)
    _locked.pop(key, None)


def _set_session(response: Response, user_id: int) -> None:
    response.set_cookie(
        key=settings.session_cookie,
        value=create_token(user_id),
        max_age=settings.session_ttl_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "prod",
        path="/",
    )


@router.post("/login")
async def login(
    payload: LoginIn,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> dict:
    key = _key(request, payload.username)
    _check_locked(key)

    user = await session.scalar(select(User).where(User.username == payload.username))
    valid = user is not None and verify_password(user.password_hash, payload.password)
    if not valid or not user.is_active:
        _record_failure(key)
        raise AppError("AUTH_FAILED", "账号或密码错误", 401)

    _clear_failures(key)
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
    user.last_login_at = _now()
    session.add(AuditLog(user_id=user.id, action="login", target=user.username))
    await session.commit()
    await session.refresh(user)

    _set_session(response, user.id)
    return {"user": UserOut.model_validate(user).model_dump()}


@router.post("/logout", status_code=204)
async def logout(response: Response) -> None:
    response.delete_cookie(settings.session_cookie, path="/")


@router.get("/me")
async def me(user: User = Depends(get_current_user)) -> dict:
    return {"user": UserOut.model_validate(user).model_dump()}


@router.post("/password")
async def change_password(
    payload: PasswordChangeIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if not verify_password(user.password_hash, payload.old_password):
        raise AppError("AUTH_FAILED", "原密码不正确", 400)
    if payload.old_password == payload.new_password:
        raise AppError("VALIDATION_ERROR", "新密码不能与原密码相同", 422)
    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    session.add(AuditLog(user_id=user.id, action="change_password", target=user.username))
    await session.commit()
    return {"ok": True}