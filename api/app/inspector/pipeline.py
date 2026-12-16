from __future__ import annotations

import asyncio
import statistics
from pathlib import Path

import cv2
import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.security import new_id
from ..models.orm import Asset, Inspection, Job, Provider, ProviderModel
from ..services.storage import abs_path

ENGINE_VERSION = "1.1"

THRESHOLDS = {
    "duration_pass": 0.3,
    "duration_warn": 0.8,
    "bitrate_pass": 0.75,
    "bitrate_warn": 0.55,
    "phash_fail": 2,
    "phash_warn": 6,
    "loop_fail": 0.95,
    "loop_warn": 0.88,
    "latency_warn": 0.2,
    "tokens_over_fail": 1.15,
    "tokens_under_warn": 0.85,
    "fps_warn": 20,
    "min_samples": 3,
}

RESOLUTION_HEIGHT = {"480p": 480, "720p": 720, "1080p": 1080}
TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
WATERMARK_FAIL = 0.80
WATERMARK_WARN = 0.65


def _check(key: str, level: str, title: str, detail: str, evidence: dict | None = None) -> dict:
    return {
        "key": key,
        "level": level,
        "title": title,
        "detail": detail,
        "evidence": evidence or {},
    }


def _dhash(frame: np.ndarray) -> int:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    resized = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    value = 0
    for bit in diff.flatten():
        value = (value << 1) | int(bit)
    return value


def _hamming(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return 64


def _read_frames(path, times_ms: list[float]) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(path))
    frames: list[np.ndarray] = []
    try:
        for moment in times_ms:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, moment))
            ok, frame = cap.read()
            if ok and frame is not None:
                frames.append(frame)
    finally:
        cap.release()
    return frames


def _load_templates() -> list[tuple[str, np.ndarray]]:
    if not TEMPLATE_DIR.exists():
        return []
    templates: list[tuple[str, np.ndarray]] = []
    for path in sorted(TEMPLATE_DIR.glob("*.png")):
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is not None:
            templates.append((path.stem, image))
    return templates


def _match_watermark(
    frames: list[np.ndarray], templates: list[tuple[str, np.ndarray]]
) -> tuple[float, str]:
    best_score = 0.0
    best_name = ""
    for frame in frames:
        height, width = frame.shape[:2]
        rois = [
            frame[: int(height * 0.2), : int(width * 0.24)],
            frame[: int(height * 0.2), int(width * 0.76) :],
            frame[int(height * 0.8) :, : int(width * 0.24)],
            frame[int(height * 0.8) :, int(width * 0.76) :],
        ]
        for name, template in templates:
            for roi in rois:
                if roi.shape[0] < template.shape[0] or roi.shape[1] < template.shape[1]:
                    continue
                result = cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED)
                score = float(result.max())
                if score > best_score:
                    best_score = score
                    best_name = name
    return best_score, best_name


def _hist(frame: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [32, 32], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    return hist


async def _same_request(session: AsyncSession, job: Job, other_id: str) -> bool:
    """两条任务是否是同提示词、同参数、同种子的请求（此时结果相同是正常的）。"""
    if job.seed is None:
        return False
    other = await session.get(Job, other_id)
    return bool(
        other is not None
        and other.seed == job.seed
        and other.prompt_hash == job.prompt_hash
        and other.ratio == job.ratio
        and other.duration == job.duration
        and other.resolution == job.resolution
    )


async def run_inspection(session: AsyncSession, job: Job, asset: Asset) -> Inspection:
    path = abs_path(asset.rel_path)
    duration_s = (asset.duration_ms or 0) / 1000
    checks: list[dict] = []

    moments = [duration_s * 1000 * ratio for ratio in (0.25, 0.5, 0.75)]
    frames = await asyncio.to_thread(_read_frames, path, moments)
    if frames:
        asset.phash = f"{_dhash(frames[len(frames) // 2]):016x}"

    # 1. duration
    diff = abs(duration_s - job.duration)
    if diff <= THRESHOLDS["duration_pass"]:
        checks.append(
            _check(
                "duration_match",
                "pass",
                "时长",
                f"请求 {job.duration}s，实际 {duration_s:.2f}s",
                {"requested": job.duration, "actual": round(duration_s, 3)},
            )
        )
    else:
        level = "warn" if diff <= THRESHOLDS["duration_warn"] else "fail"
        checks.append(
            _check(
                "duration_match",
                level,
                "时长",
                f"请求 {job.duration}s，实际 {duration_s:.2f}s，偏差 {diff:.2f}s",
                {"requested": job.duration, "actual": round(duration_s, 3)},
            )
        )

    # 2. resolution
    expected_height = RESOLUTION_HEIGHT.get(job.resolution or "")
    if expected_height is None:
        checks.append(_check("resolution_match", "pass", "分辨率", "未指定分辨率，跳过"))
    elif asset.width and asset.height and min(asset.width, asset.height) == expected_height:
        checks.append(
            _check(
                "resolution_match",
                "pass",
                "分辨率",
                f"请求 {job.resolution}，实际 {asset.width}x{asset.height}",
                {"width": asset.width, "height": asset.height},
            )
        )
    else:
        checks.append(
            _check(
                "resolution_match",
                "fail",
                "分辨率",
                f"请求 {job.resolution}，实际 {asset.width}x{asset.height}",
                {"width": asset.width, "height": asset.height},
            )
        )

    # 3. bitrate baseline
    rows = (
        await session.scalars(
            select(Asset.bit_rate)
            .join(Job, Asset.job_id == Job.id)
            .where(
                Job.provider_model_id == job.provider_model_id,
                Job.resolution == job.resolution,
                Job.id != job.id,
                Asset.kind == "video",
                Asset.bit_rate.is_not(None),
            )
            .limit(200)
        )
    ).all()
    samples = [int(value) for value in rows if value]
    if len(samples) < THRESHOLDS["min_samples"] or not asset.bit_rate:
        checks.append(
            _check(
                "bitrate_baseline",
                "pass",
                "码率",
                f"基线样本 {len(samples)} 条，不足 {THRESHOLDS['min_samples']} 条，仅记录",
                {"bit_rate": asset.bit_rate, "samples": len(samples)},
            )
        )
    else:
        median = statistics.median(samples)
        ratio = asset.bit_rate / median
        level = "pass"
        if ratio < THRESHOLDS["bitrate_warn"]:
            level = "fail"
        elif ratio < THRESHOLDS["bitrate_pass"]:
            level = "warn"
        checks.append(
            _check(
                "bitrate_baseline",
                level,
                "码率",
                f"实际 {asset.bit_rate}，同规格中位数 {int(median)}，比值 {ratio:.2f}",
                {"bit_rate": asset.bit_rate, "median": int(median), "ratio": round(ratio, 3)},
            )
        )

    # 4. sha256 duplicate
    duplicate = await session.scalar(
        select(Asset)
        .where(
            Asset.sha256 == asset.sha256,
            Asset.job_id != job.id,
            Asset.kind == "video",
        )
        .limit(1)
    )
    if duplicate is not None:
        same_source = await _same_request(session, job, duplicate.job_id)
        checks.append(
            _check(
                "sha256_duplicate",
                "warn" if same_source else "fail",
                "文件复用",
                (
                    f"与任务 {duplicate.job_id} 的文件完全相同；两者提示词与种子一致，"
                    "多半是同一上游（可据此判断两家中转是同一货源）"
                    if same_source
                    else f"与任务 {duplicate.job_id} 的文件完全相同，疑似拿旧视频充数"
                ),
                {"duplicate_job": duplicate.job_id, "same_request": same_source},
            )
        )
    else:
        checks.append(_check("sha256_duplicate", "pass", "文件复用", "未发现相同文件"))

    # 5. phash duplicate
    if asset.phash:
        others = (
            await session.scalars(
                select(Asset)
                .where(
                    Asset.kind == "video",
                    Asset.job_id != job.id,
                    Asset.phash.is_not(None),
                )
                .order_by(Asset.created_at.desc())
                .limit(1000)
            )
        ).all()
        distances = sorted(
            (_hamming(asset.phash, other.phash or ""), other.job_id) for other in others
        )
        if distances and distances[0][0] <= THRESHOLDS["phash_fail"]:
            same_source = await _same_request(session, job, distances[0][1])
            checks.append(
                _check(
                    "phash_duplicate",
                    "warn" if same_source else "fail",
                    "画面复用",
                    f"与任务 {distances[0][1]} 的画面几乎相同（距离 {distances[0][0]}）"
                    + ("；提示词与种子一致，可能是同一上游" if same_source else ""),
                    {
                        "distance": distances[0][0],
                        "job": distances[0][1],
                        "same_request": same_source,
                    },
                )
            )
        elif distances and distances[0][0] <= THRESHOLDS["phash_warn"]:
            checks.append(
                _check(
                    "phash_duplicate",
                    "warn",
                    "画面复用",
                    f"与任务 {distances[0][1]} 的画面高度相似（距离 {distances[0][0]}）",
                    {"distance": distances[0][0], "job": distances[0][1]},
                )
            )
        else:
            checks.append(_check("phash_duplicate", "pass", "画面复用", "未发现相似画面"))

    # 6. loop detection
    if duration_s < 8:
        checks.append(_check("loop_detect", "pass", "循环拼接", "时长不足 8s，跳过"))
    else:
        seconds = int(duration_s)
        loop_frames = await asyncio.to_thread(
            _read_frames, path, [index * 1000.0 for index in range(seconds)]
        )
        if len(loop_frames) >= 8:
            half = len(loop_frames) // 2
            hists = [_hist(frame) for frame in loop_frames]
            scores = []
            for index in range(max(0, half - 2), min(len(loop_frames), half + 2)):
                other = index - half
                if 0 <= other < len(hists):
                    scores.append(
                        float(cv2.compareHist(hists[index], hists[other], cv2.HISTCMP_CORREL))
                    )
            best = max(scores) if scores else 0.0
            if best >= THRESHOLDS["loop_fail"]:
                checks.append(
                    _check(
                        "loop_detect",
                        "fail",
                        "循环拼接",
                        f"前后半段相似度 {best:.3f}，疑似循环拼接",
                        {"similarity": round(best, 3)},
                    )
                )
            elif best >= THRESHOLDS["loop_warn"]:
                checks.append(
                    _check(
                        "loop_detect",
                        "warn",
                        "循环拼接",
                        f"前后半段相似度 {best:.3f}",
                        {"similarity": round(best, 3)},
                    )
                )
            else:
                checks.append(
                    _check(
                        "loop_detect",
                        "pass",
                        "循环拼接",
                        f"前后半段相似度 {best:.3f}",
                        {"similarity": round(best, 3)},
                    )
                )
        else:
            checks.append(_check("loop_detect", "pass", "循环拼接", "采样帧不足，跳过"))

    # 7. watermark
    templates = _load_templates()
    if not templates:
        checks.append(
            _check(
                "watermark_template",
                "pass",
                "水印",
                "未配置水印模板，跳过（把 PNG 放到 inspector/templates 即可启用）",
            )
        )
    else:
        watermark_frames = frames or await asyncio.to_thread(
            _read_frames, path, [duration_s * 1000 * ratio for ratio in (0.1, 0.5, 0.9)]
        )
        best_score, best_name = await asyncio.to_thread(
            _match_watermark, watermark_frames, templates
        )
        if best_score >= WATERMARK_FAIL:
            checks.append(
                _check(
                    "watermark_template",
                    "fail",
                    "水印",
                    f"命中水印模板 {best_name}，相似度 {best_score:.2f}",
                    {"template": best_name, "score": round(best_score, 3)},
                )
            )
        elif best_score >= WATERMARK_WARN:
            checks.append(
                _check(
                    "watermark_template",
                    "warn",
                    "水印",
                    f"疑似水印模板 {best_name}，相似度 {best_score:.2f}",
                    {"template": best_name, "score": round(best_score, 3)},
                )
            )
        else:
            checks.append(
                _check(
                    "watermark_template",
                    "pass",
                    "水印",
                    f"最高相似度 {best_score:.2f}，未命中",
                    {"score": round(best_score, 3)},
                )
            )

    # 8. response fields
    raw = job.raw_response_json or {}
    model = raw.get("model")
    model_row = await session.get(ProviderModel, job.provider_model_id)
    if not model:
        checks.append(_check("response_fields", "warn", "响应字段", "响应未回显 model"))
    elif model_row is not None and model != model_row.upstream_model:
        checks.append(
            _check(
                "response_fields",
                "fail",
                "响应字段",
                f"响应 model={model}，请求 {model_row.upstream_model}",
                {"response_model": model, "requested": model_row.upstream_model},
            )
        )
    elif not raw.get("usage") and not raw.get("quote"):
        checks.append(_check("response_fields", "warn", "响应字段", "响应未回传用量或报价"))
    else:
        billed = (
            "usage"
            if raw.get("usage")
            else f"报价 {raw.get('quote')} {raw.get('currency') or ''}".strip()
        )
        checks.append(_check("response_fields", "pass", "响应字段", f"model 与 {billed} 均已回显"))

    # 9. token billing vs delivered video
    usage = raw.get("usage") or {}
    reported = usage.get("completion_tokens") or usage.get("total_tokens")
    fps = asset.fps or raw.get("framespersecond")
    if not reported or not (asset.width and asset.height and fps and duration_s):
        checks.append(
            _check("usage_tokens", "pass", "计费核对", "未回传 token 用量或视频信息不全，跳过")
        )
    else:
        expected = asset.width * asset.height * float(fps) * duration_s / 1024
        ratio = float(reported) / expected if expected else 1.0
        evidence = {
            "reported_tokens": int(reported),
            "expected_tokens": int(expected),
            "ratio": round(ratio, 3),
            "formula": "宽×高×帧率×时长÷1024",
        }
        if ratio > THRESHOLDS["tokens_over_fail"]:
            checks.append(
                _check(
                    "usage_tokens",
                    "fail",
                    "计费核对",
                    f"计费 {int(reported)} token，实际交付视频只值约 {int(expected)} token，"
                    f"多计 {ratio - 1:.0%}",
                    evidence,
                )
            )
        elif ratio < THRESHOLDS["tokens_under_warn"]:
            checks.append(
                _check(
                    "usage_tokens",
                    "warn",
                    "计费核对",
                    f"计费 {int(reported)} token，与实际视频（约 {int(expected)}）不符，"
                    "用量数据可能不真实",
                    evidence,
                )
            )
        else:
            checks.append(
                _check(
                    "usage_tokens",
                    "pass",
                    "计费核对",
                    f"计费 {int(reported)} token，与实际视频一致（比值 {ratio:.2f}）",
                    evidence,
                )
            )

    # 10. spec echo: 上游声称的规格 vs 实际文件
    problems: list[str] = []
    claimed_res = str(raw.get("resolution") or "")
    claimed_height = RESOLUTION_HEIGHT.get(claimed_res)
    if claimed_height and asset.height and min(asset.width or 0, asset.height) != claimed_height:
        problems.append(f"声称 {claimed_res}，实际 {asset.width}x{asset.height}")
    claimed_size = str(raw.get("size") or "")
    if "x" in claimed_size and asset.width and asset.height:
        try:
            cw, ch = (int(v) for v in claimed_size.lower().split("x", 1))
            if (cw, ch) != (asset.width, asset.height):
                problems.append(f"声称 {claimed_size}，实际 {asset.width}x{asset.height}")
        except ValueError:
            pass
    claimed_fps = raw.get("framespersecond")
    if claimed_fps and asset.fps and abs(float(claimed_fps) - asset.fps) > 1:
        problems.append(f"声称 {claimed_fps}fps，实际 {asset.fps}fps")
    claimed_duration = raw.get("duration") or raw.get("seconds")
    if isinstance(claimed_duration, str):
        try:
            claimed_duration = float(claimed_duration.rstrip("s"))
        except ValueError:
            claimed_duration = None
    if claimed_duration and abs(float(claimed_duration) - duration_s) > THRESHOLDS["duration_warn"]:
        problems.append(f"声称 {claimed_duration}s，实际 {duration_s:.2f}s")
    if problems:
        checks.append(
            _check(
                "spec_echo",
                "fail",
                "规格一致性",
                "；".join(problems),
                {
                    "claimed": {
                        "resolution": claimed_res,
                        "fps": claimed_fps,
                        "duration": claimed_duration,
                    }
                },
            )
        )
    elif asset.fps and asset.fps < THRESHOLDS["fps_warn"]:
        checks.append(
            _check(
                "spec_echo",
                "warn",
                "规格一致性",
                f"帧率只有 {asset.fps}fps，可能是低配模型",
                {"fps": asset.fps},
            )
        )
    else:
        checks.append(_check("spec_echo", "pass", "规格一致性", "上游声称的规格与实际文件一致"))

    # 11. latency anomaly
    provider = await session.get(Provider, job.provider_id)
    if provider is None or not job.latency_ms:
        checks.append(_check("latency_anomaly", "pass", "耗时异常", "无耗时数据，跳过"))
    else:
        history = (
            await session.scalars(
                select(Job.latency_ms)
                .where(
                    Job.provider_id == job.provider_id,
                    Job.id != job.id,
                    Job.status == "succeeded",
                    Job.latency_ms.is_not(None),
                )
                .order_by(Job.finished_at.desc())
                .limit(100)
            )
        ).all()
        values = sorted(int(value) for value in history if value)
        if len(values) < 3:
            checks.append(
                _check(
                    "latency_anomaly",
                    "pass",
                    "耗时异常",
                    f"历史样本 {len(values)} 条，不足 3 条，跳过",
                    {"samples": len(values)},
                )
            )
        else:
            mid = len(values) // 2
            p50 = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
            ratio = job.latency_ms / p50 if p50 else 1.0
            if ratio < THRESHOLDS["latency_warn"]:
                checks.append(
                    _check(
                        "latency_anomaly",
                        "warn",
                        "耗时异常",
                        f"本次 {job.latency_ms}ms，历史 P50 {int(p50)}ms，疑似缓存",
                        {"latency_ms": job.latency_ms, "p50_ms": int(p50)},
                    )
                )
            else:
                checks.append(
                    _check(
                        "latency_anomaly",
                        "pass",
                        "耗时异常",
                        f"本次 {job.latency_ms}ms，历史 P50 {int(p50)}ms",
                        {"latency_ms": job.latency_ms, "p50_ms": int(p50)},
                    )
                )

    fails = sum(1 for item in checks if item["level"] == "fail")
    warns = sum(1 for item in checks if item["level"] == "warn")
    verdict = "red" if fails else ("yellow" if warns else "green")
    score = max(0, 100 - fails * 40 - warns * 15)

    existing = await session.scalar(select(Inspection).where(Inspection.job_id == job.id))
    if existing is None:
        inspection = Inspection(
            id=new_id("i"),
            job_id=job.id,
            verdict=verdict,
            score=score,
            checks_json=checks,
            engine_version=ENGINE_VERSION,
        )
        session.add(inspection)
    else:
        existing.verdict = verdict
        existing.score = score
        existing.checks_json = checks
        existing.engine_version = ENGINE_VERSION
        inspection = existing

    await session.commit()
    return inspection
