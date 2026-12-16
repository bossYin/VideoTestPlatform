from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime

import httpx
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..core.security import new_id
from ..models.orm import Asset, Job
from .media import extract_cover, parse_fps, probe
from .storage import abs_path, rel_cover, rel_video


class DownloadError(Exception):
    pass


async def fetch_asset(
    http: httpx.AsyncClient,
    session: AsyncSession,
    job: Job,
    url: str,
    headers: dict[str, str] | None = None,
) -> Asset:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    rel = rel_video(job.id, day)
    path = abs_path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")

    limit = settings.max_video_mb * 1024 * 1024
    digest = hashlib.sha256()
    size = 0

    try:
        async with http.stream(
            "GET",
            url,
            headers=headers or None,
            timeout=httpx.Timeout(180.0),
            follow_redirects=True,  # 跨域跳转时 httpx 会去掉 Authorization
        ) as response:
            if response.status_code >= 300:
                raise DownloadError(f"下载失败 HTTP {response.status_code}")
            with open(tmp, "wb") as handle:  # noqa: ASYNC230  按 1MB 分块写本地盘，阻塞可忽略
                async for chunk in response.aiter_bytes(1 << 20):
                    size += len(chunk)
                    if size > limit:
                        raise DownloadError(f"文件超过 {settings.max_video_mb}MB 限制")
                    digest.update(chunk)
                    handle.write(chunk)
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise

    try:
        meta = await asyncio.to_thread(probe, path)
    except Exception as exc:  # noqa: BLE001
        path.unlink(missing_ok=True)
        raise DownloadError(f"ffprobe 解析失败：{exc}") from exc

    streams = meta.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    fmt = meta.get("format", {})
    duration = float(fmt.get("duration") or 0)

    cover_rel = rel_cover(job.id, day)
    cover_path = abs_path(cover_rel)
    cover_ok = True
    try:
        await asyncio.to_thread(extract_cover, path, cover_path, min(1.0, max(duration / 2, 0.1)))
    except Exception:  # noqa: BLE001
        cover_ok = False

    await session.execute(delete(Asset).where(Asset.job_id == job.id))

    asset = Asset(
        id=new_id("a"),
        job_id=job.id,
        kind="video",
        rel_path=rel,
        sha256=digest.hexdigest(),
        bytes=size,
        width=video.get("width"),
        height=video.get("height"),
        duration_ms=int(duration * 1000),
        fps=parse_fps(video.get("r_frame_rate")),
        codec=video.get("codec_name"),
        bit_rate=int(float(fmt.get("bit_rate") or 0)),
        probe_json=meta,
    )
    session.add(asset)

    if cover_ok:
        session.add(
            Asset(
                id=new_id("a"),
                job_id=job.id,
                kind="cover",
                rel_path=cover_rel,
                bytes=cover_path.stat().st_size,
            )
        )

    await session.commit()
    await session.refresh(asset)
    return asset
