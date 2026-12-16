from __future__ import annotations

from datetime import UTC

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_session
from ..core.errors import AppError
from ..deps import get_current_user
from ..models.orm import AuditLog, Prompt, User

router = APIRouter()


class PromptIn(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    body: str = Field(min_length=1, max_length=2000)
    category: str | None = Field(default=None, max_length=32)


class PromptPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=128)
    body: str | None = Field(default=None, min_length=1, max_length=2000)
    category: str | None = Field(default=None, max_length=32)


def _out(prompt: Prompt, username: str | None, user: User) -> dict:
    created = prompt.created_at
    if created and created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return {
        "id": prompt.id,
        "title": prompt.title,
        "body": prompt.body,
        "category": prompt.category or "",
        "created_by": username,
        "created_at": created.isoformat() if created else None,
        "editable": user.role == "admin" or prompt.created_by == user.id,
    }


def _clean_category(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


async def _editable(session: AsyncSession, prompt_id: int, user: User) -> Prompt:
    prompt = await session.get(Prompt, prompt_id)
    if prompt is None:
        raise AppError("NOT_FOUND", "提示词不存在", 404)
    if user.role != "admin" and prompt.created_by != user.id:
        raise AppError("FORBIDDEN", "只能修改自己保存的提示词", 403)
    return prompt


@router.get("")
async def list_prompts(
    category: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=100),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    stmt = (
        select(Prompt, User.username)
        .outerjoin(User, Prompt.created_by == User.id)
        .order_by(Prompt.category, Prompt.id.desc())
    )
    if category:
        stmt = stmt.where(Prompt.category == category)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(Prompt.title.like(like) | Prompt.body.like(like))
    rows = (await session.execute(stmt)).all()
    categories = sorted(
        {c for c in (await session.scalars(select(Prompt.category).distinct())).all() if c}
    )
    return {
        "items": [_out(p, name, user) for p, name in rows],
        "categories": categories,
    }


@router.post("", status_code=201)
async def create_prompt(
    payload: PromptIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    prompt = Prompt(
        title=payload.title.strip(),
        body=payload.body.strip(),
        category=_clean_category(payload.category),
        tags_json=[],
        created_by=user.id,
    )
    session.add(prompt)
    await session.flush()
    session.add(
        AuditLog(
            user_id=user.id,
            action="create_prompt",
            target=str(prompt.id),
            detail_json={"title": prompt.title},
        )
    )
    await session.commit()
    return _out(prompt, user.username, user)


@router.patch("/{prompt_id}")
async def update_prompt(
    prompt_id: int,
    payload: PromptPatch,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    prompt = await _editable(session, prompt_id, user)
    if payload.title is not None:
        prompt.title = payload.title.strip()
    if payload.body is not None:
        prompt.body = payload.body.strip()
    if "category" in payload.model_fields_set:
        prompt.category = _clean_category(payload.category)
    session.add(
        AuditLog(
            user_id=user.id,
            action="update_prompt",
            target=str(prompt.id),
            detail_json={"title": prompt.title},
        )
    )
    await session.commit()
    owner = await session.get(User, prompt.created_by) if prompt.created_by else None
    return _out(prompt, owner.username if owner else None, user)


@router.delete("/{prompt_id}", status_code=204)
async def delete_prompt(
    prompt_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> None:
    prompt = await _editable(session, prompt_id, user)
    session.add(
        AuditLog(
            user_id=user.id,
            action="delete_prompt",
            target=str(prompt.id),
            detail_json={"title": prompt.title},
        )
    )
    await session.delete(prompt)
    await session.commit()
