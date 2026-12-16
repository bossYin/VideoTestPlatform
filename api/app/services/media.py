from __future__ import annotations

import json
import subprocess
from pathlib import Path

from ..core.config import settings


def probe(path: Path) -> dict:
    result = subprocess.run(
        [
            settings.ffprobe_bin,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout)


def parse_fps(value: str | None) -> float | None:
    if not value or value == "0/0":
        return None
    if "/" in value:
        num, den = value.split("/", 1)
        try:
            return round(float(num) / float(den), 3)
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(value)
    except ValueError:
        return None


def extract_cover(video: Path, image: Path, at: float = 1.0) -> None:
    subprocess.run(
        [
            settings.ffmpeg_bin,
            "-y",
            "-v",
            "error",
            "-ss",
            str(at),
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(image),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
