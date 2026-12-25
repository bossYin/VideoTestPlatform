"""参考图 / 参考视频：上传落盘、批次校验、提交前解析成上游可用的地址。"""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.base import Reference
from ..core.config import settings
from ..core.errors import AppError
from ..models.orm import RefFile
from .storage import abs_path

IMAGE_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
VIDEO_EXT = {".mp4": "video/mp4", ".mov": "video/quicktime"}

IMAGE_ROLES = {"first_frame": "首帧", "last_frame": "尾帧", "reference_image": "参考图"}
VIDEO_ROLES = {"reference_video": "参考视频"}

MAX_IMAGES = 9
MAX_VIDEOS = 3


def kind_for(filename: str) -> tuple[str, str]:
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXT:
        return "image", IMAGE_EXT[ext]
    if ext in VIDEO_EXT:
        return "video", VIDEO_EXT[ext]
    raise AppError("VALIDATION_ERROR", "只支持 jpg / png / webp 图片和 mp4 / mov 视频", 422)


def rel_ref(ref_id: str, ext: str) -> str:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    return f"references/{day}/{ref_id}{ext}"


def sign(ref_id: str) -> str:
    digest = hmac.new(
        settings.app_secret.encode("utf-8"), f"ref:{ref_id}".encode(), hashlib.sha256
    ).hexdigest()
    return digest[:32]


def verify_sig(ref_id: str, sig: str) -> bool:
    return hmac.compare_digest(sign(ref_id), sig or "")


def public_url(ref_id: str) -> str | None:
    base = settings.public_base_url.strip().rstrip("/")
    if not base:
        return None
    return f"{base}/api/public/refs/{ref_id}?sig={sign(ref_id)}"


def _is_http(url: str) -> bool:
    return url.startswith("http://") or url.startswith("https://")


async def normalize_refs(session: AsyncSession, refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """校验批次里的参考素材，返回要存进 jobs.refs_json 的规范列表。"""
    if not refs:
        return []

    ids = [r.get("ref_id") for r in refs if r.get("ref_id")]
    files = (
        {f.id: f for f in (await session.scalars(select(RefFile).where(RefFile.id.in_(ids)))).all()}
        if ids
        else {}
    )

    out: list[dict[str, Any]] = []
    for item in refs:
        ref_id = item.get("ref_id")
        url = (item.get("url") or "").strip()
        if ref_id:
            ref_file = files.get(ref_id)
            if ref_file is None:
                raise AppError("VALIDATION_ERROR", "参考素材不存在或已过期，请重新上传", 422)
            kind = ref_file.kind
            entry: dict[str, Any] = {"kind": kind, "ref_id": ref_id, "name": ref_file.filename}
        elif url:
            if not _is_http(url):
                raise AppError("VALIDATION_ERROR", "参考素材链接必须以 http(s):// 开头", 422)
            kind = item.get("kind") or ""
            if kind not in ("image", "video"):
                raise AppError("VALIDATION_ERROR", "请注明链接是图片还是视频", 422)
            entry = {"kind": kind, "url": url, "name": url.rsplit("/", 1)[-1][:80]}
        else:
            raise AppError("VALIDATION_ERROR", "参考素材缺少文件或链接", 422)

        roles = IMAGE_ROLES if kind == "image" else VIDEO_ROLES
        role = item.get("role") or ("reference_image" if kind == "image" else "reference_video")
        if role not in roles:
            raise AppError("VALIDATION_ERROR", f"参考素材用途不正确：{role}", 422)
        entry["role"] = role
        out.append(entry)

    images = [r for r in out if r["kind"] == "image"]
    videos = [r for r in out if r["kind"] == "video"]
    if len(images) > MAX_IMAGES:
        raise AppError("VALIDATION_ERROR", f"参考图最多 {MAX_IMAGES} 张", 422)
    if len(videos) > MAX_VIDEOS:
        raise AppError("VALIDATION_ERROR", f"参考视频最多 {MAX_VIDEOS} 个", 422)
    roles = [r["role"] for r in images]
    if roles.count("first_frame") > 1 or roles.count("last_frame") > 1:
        raise AppError("VALIDATION_ERROR", "首帧、尾帧各只能有一张", 422)
    if ("first_frame" in roles or "last_frame" in roles) and ("reference_image" in roles or videos):
        raise AppError(
            "VALIDATION_ERROR",
            "首尾帧模式不能和参考图 / 参考视频混用，请二选一",
            422,
        )
    return out


def ref_out(ref: dict[str, Any]) -> dict[str, Any]:
    """refs_json 里的一项 → 前端可直接展示、也能原样再提交的素材信息。"""
    url = f"/api/references/{ref['ref_id']}/file" if ref.get("ref_id") else ref.get("url")
    return {
        "key": ref.get("ref_id") or ref.get("url") or "",
        "kind": ref.get("kind"),
        "role": ref.get("role"),
        "name": ref.get("name"),
        "ref_id": ref.get("ref_id"),
        "url": url,
    }


def refs_out(refs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [ref_out(r) for r in refs or []]


def has_uploaded_video(refs: list[dict[str, Any]]) -> bool:
    return any(r["kind"] == "video" and r.get("ref_id") for r in refs)


async def resolve_refs(
    session: AsyncSession,
    refs: list[dict[str, Any]] | None,
    video_as_data_url: bool = False,
) -> list[Reference]:
    """提交前把 refs_json 转成上游可访问的地址。

    图片一律转 data URL；上传的视频按平台能力，转 data URL 或公网签名链接。
    """
    result: list[Reference] = []
    for item in refs or []:
        kind = item["kind"]
        role = item["role"]
        if item.get("url"):
            result.append(Reference(kind=kind, role=role, url=item["url"]))
            continue
        ref_file = await session.get(RefFile, item.get("ref_id"))
        if ref_file is None:
            raise AppError("VALIDATION_ERROR", "参考素材文件已不存在", 422)
        if kind == "image" or video_as_data_url:
            data = abs_path(ref_file.rel_path).read_bytes()
            encoded = base64.b64encode(data).decode("ascii")
            result.append(
                Reference(kind=kind, role=role, url=f"data:{ref_file.mime};base64,{encoded}")
            )
        else:
            url = public_url(ref_file.id)
            if not url:
                raise AppError("VALIDATION_ERROR", "未配置 PUBLIC_BASE_URL，无法提交参考视频", 422)
            result.append(Reference(kind=kind, role=role, url=url))
    return result
