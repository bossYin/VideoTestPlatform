from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_session
from ..core.errors import AppError
from ..deps import get_current_user
from ..models.orm import Asset, User
from ..services.storage import abs_path

router = APIRouter()


async def _get_asset(session: AsyncSession, asset_id: str) -> Asset:
    asset = await session.get(Asset, asset_id)
    if asset is None:
        raise AppError("NOT_FOUND", "资源不存在", 404)
    return asset


def _existing_path(asset: Asset):
    path = abs_path(asset.rel_path)
    if not path.exists():
        raise AppError("ASSET_EXPIRED", "文件已清理或过期", 410)
    return path


@router.get("/{asset_id}/file")
async def get_asset_file(
    asset_id: str,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    asset = await _get_asset(session, asset_id)
    path = _existing_path(asset)
    return FileResponse(
        path,
        media_type="video/mp4",
        headers={"Content-Disposition": "inline"},
    )


@router.get("/{asset_id}/thumb")
async def get_asset_thumb(
    asset_id: str,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    asset = await _get_asset(session, asset_id)
    path = _existing_path(asset)
    return FileResponse(path, media_type="image/jpeg")
