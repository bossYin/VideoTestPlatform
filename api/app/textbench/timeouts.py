"""上游超时：调用跑到中转的单次时长上限才断开（docs/11 · 11.9）。

2026-12-21 起实测两家中转都在 900 秒整把请求断掉，返回的是普通的「请求未完成」，看不出是超时，
只能按耗时识别。重发一样会被断，所以不重试；没在时限内做出来算模型没做出来，记 0 分，
不像其他调用失败那样剔除（剔除等于替慢模型拿掉难题，分数偏高）。
"""

from __future__ import annotations

from typing import Any

from ..models.orm import TextJob
from .suite import ProbeItem

UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
# 单次调用跑了这么久才失败，就认为是撞上了中转的 900 秒上限（留 30 秒余量）
UPSTREAM_LIMIT_S = 870
# 判分汇总要用题型和难度的类别；其他类别不写判分记录
GRADED = ("code", "contest", "tools")
# 计入得分的类别；指纹题和画图题没有得分，超时只记错误码
SCORED = (*GRADED, "long_context")


def hit_limit(elapsed_s: float, *, retryable: bool, code: str = "") -> bool:
    """只认可重试的失败（5xx、断流、网络错误）；鉴权、参数错误和限流不算超时。"""
    return retryable and code != "PROVIDER_RATE_LIMIT" and elapsed_s >= UPSTREAM_LIMIT_S


def timeout_grade(item: ProbeItem) -> dict[str, Any] | None:
    if item.category not in GRADED:
        return None
    return {
        "type": item.data.get("type"),
        "difficulty": item.data.get("difficulty"),
        "status": "upstream_timeout",
        "error": "跑到中转的时长上限还没做完",
    }


def job_score(job: TextJob) -> float | None:
    """计入能力分的得分：成功的取判分结果，上游超时记 0 分，其他调用失败为 None（不计入）。"""
    if job.status == "succeeded":
        return job.score
    if job.status == "failed" and job.error_code == UPSTREAM_TIMEOUT:
        return 0.0
    return None
