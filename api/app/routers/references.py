from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..core.db import get_session
from ..core.errors import AppError
from ..core.security import new_id
from ..deps import get_current_user
from ..models.orm import RefFile, User
from ..services.references import kind_for, public_url, rel_ref, verify_sig
from ..services.storage import abs_path

router = APIRouter()
public_router = APIRouter()


def _out(ref: RefFile) -> dict:
    return {
        "id": ref.id,
        "kind": ref.kind,
        "filename": ref.filename,
        "mime": ref.mime,
        "bytes": ref.bytes,
        "url": f"/api/references/{ref.id}/file",
        "public": public_url(ref.id) is not None,
    }


@router.post("", status_code=201)
async def upload_reference(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    filename = Path(file.filename or "upload").name
    kind, mime = kind_for(filename)
    limit_mb = settings.ref_image_max_mb if kind == "image" else settings.ref_video_max_mb
    limit = limit_mb * 1024 * 1024

    ref_id = new_id("r")
    rel = rel_ref(ref_id, Path(filename).suffix.lower())
    path = abs_path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")

    digest = hashlib.sha256()
    size = 0
    try:
        with open(tmp, "wb") as handle:  # noqa: ASYNC230  按 1MB 分块写本地盘，阻塞可忽略
            while True:
                chunk = await file.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise AppError(
                        "VALIDATION_ERROR",
                        f"{'图片' if kind == 'image' else '视频'}不能超过 {limit_mb}MB",
                        422,
                    )
                digest.update(chunk)
                handle.write(chunk)
        if size == 0:
            raise AppError("VALIDATION_ERROR", "文件为空", 422)
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise

    ref = RefFile(
        id=ref_id,
        kind=kind,
        filename=filename[:255],
        rel_path=rel,
        mime=mime,
        bytes=size,
        sha256=digest.hexdigest(),
        created_by=user.id,
    )
    session.add(ref)
    await session.commit()
    return _out(ref)


async def _file(session: AsyncSession, ref_id: str) -> tuple[RefFile, Path]:
    ref = await session.get(RefFile, ref_id)
    if ref is None:
        raise AppError("NOT_FOUND", "参考素材不存在", 404)
    path = abs_path(ref.rel_path)
    if not path.exists():
        raise AppError("ASSET_EXPIRED", "文件已清理", 410)
    return ref, path


@router.get("/{ref_id}/file")
async def get_reference_file(
    ref_id: str,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    ref, path = await _file(session, ref_id)
    return FileResponse(path, media_type=ref.mime)


@public_router.get("/{ref_id}")
async def get_public_reference(
    ref_id: str,
    sig: str = Query(default=""),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    """供上游平台拉取参考素材，用签名代替登录。"""
    if not verify_sig(ref_id, sig):
        raise AppError("FORBIDDEN", "签名无效", 403)
    ref, path = await _file(session, ref_id)
    return FileResponse(path, media_type=ref.mime)
