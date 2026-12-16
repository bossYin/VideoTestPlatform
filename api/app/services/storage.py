from __future__ import annotations

from pathlib import Path

from ..core.config import settings


def data_root() -> Path:
    return Path(settings.data_dir).resolve()


def rel_video(job_id: str, day: str) -> str:
    return f"videos/{day}/{job_id}.mp4"


def rel_cover(job_id: str, day: str) -> str:
    return f"videos/{day}/{job_id}.jpg"


def abs_path(rel: str) -> Path:
    root = data_root()
    target = (root / rel).resolve()
    if root not in target.parents and target != root:
        raise ValueError("path escapes data dir")
    return target
