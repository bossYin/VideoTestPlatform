from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_session
from ..core.errors import AppError
from ..core.security import hash_password
from ..deps import require_admin
from ..models.orm import AuditLog, User
from ..schemas.auth import UserOut
from ..schemas.users import UserCreate, UserUpdate

router = APIRouter()


async def _active_admins(session: AsyncSession) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == "admin", User.is_active.is_(True))
        )
        or 0
    )


async def _get_user(session: AsyncSession, user_id: int) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise AppError("NOT_FOUND", "用户不存在", 404)
    return user


@router.get("")
async def list_users(
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    rows = (await session.scalars(select(User).order_by(User.id))).all()
    return [UserOut.model_validate(u).model_dump() for u in rows]


@router.post("", status_code=201)
async def create_user(
    payload: UserCreate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    exists = await session.scalar(select(User).where(User.username == payload.username))
    if exists is not None:
        raise AppError("VALIDATION_ERROR", "用户名已存在", 422)

    user = User(
        username=payload.username,
        display_name=payload.display_name,
        role=payload.role,
        password_hash=hash_password(payload.password),
        must_change_password=True,
    )
    session.add(user)
    session.add(
        AuditLog(
            user_id=admin.id,
            action="create_user",
            target=payload.username,
            detail_json={"role": payload.role},
        )
    )
    await session.commit()
    await session.refresh(user)
    return UserOut.model_validate(user).model_dump()


@router.patch("/{user_id}")
async def update_user(
    user_id: int,
    payload: UserUpdate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    target = await _get_user(session, user_id)

    if payload.role == "member" and target.role == "admin":
        if await _active_admins(session) <= 1:
            raise AppError("VALIDATION_ERROR", "至少保留一个启用的管理员", 422)

    if payload.is_active is False:
        if target.id == admin.id:
            raise AppError("VALIDATION_ERROR", "不能停用自己的账号", 422)
        if target.role == "admin" and await _active_admins(session) <= 1:
            raise AppError("VALIDATION_ERROR", "至少保留一个启用的管理员", 422)

    if payload.display_name is not None:
        target.display_name = payload.display_name
    if payload.role is not None:
        target.role = payload.role
    if payload.is_active is not None:
        target.is_active = payload.is_active
    if payload.password:
        target.password_hash = hash_password(payload.password)
        target.must_change_password = True

    session.add(
        AuditLog(
            user_id=admin.id,
            action="update_user",
            target=target.username,
            detail_json=payload.model_dump(exclude_none=True, exclude={"password"}),
        )
    )
    await session.commit()
    await session.refresh(target)
    return UserOut.model_validate(target).model_dump()


@router.delete("/{user_id}", status_code=204)
async def deactivate_user(
    user_id: int,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> None:
    target = await _get_user(session, user_id)
    if target.id == admin.id:
        raise AppError("VALIDATION_ERROR", "不能停用自己的账号", 422)
    if target.role == "admin" and await _active_admins(session) <= 1:
        raise AppError("VALIDATION_ERROR", "至少保留一个启用的管理员", 422)
    target.is_active = False
    session.add(AuditLog(user_id=admin.id, action="deactivate_user", target=target.username))
    await session.commit()
