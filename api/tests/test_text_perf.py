"""性能与计费统计。"""

from __future__ import annotations

import pytest

from app.textbench.perf import CallStat, compare_usage, later_turns, percentile, summarize


def call(
    ok=True, ttft=100, latency=1100, prompt=10, completion=50, reasoning=None, chars=100, error=None
):
    return CallStat(ok, ttft, latency, prompt, completion, reasoning, chars, error)


def test_percentile_interpolates():
    assert percentile([], 0.5) is None
    assert percentile([5], 0.9) == 5
    assert percentile([1, 2, 3, 4], 0.5) == pytest.approx(2.5)
    assert percentile([10, 20, 30, 40, 50], 0.9) == pytest.approx(46)


def test_summarize_speed_errors_and_cost():
    stats = summarize(
        [call(), call(ttft=300, latency=2300), call(ok=False, error="PROVIDER_RATE_LIMIT")],
        price_input=2,
        price_output=8,
    )
    assert stats["succeeded"] == 2 and stats["failed"] == 1
    assert stats["error_rate"] == pytest.approx(0.333)
    assert stats["errors"] == {"PROVIDER_RATE_LIMIT": 1}
    assert stats["ttft_p50_ms"] == 200
    # 50 token / 1 秒、50 token / 2 秒
    assert stats["speed_p50_tps"] == pytest.approx(37.5)
    assert stats["tokens_per_char"] == pytest.approx(0.5)
    assert stats["cost"] == pytest.approx((20 * 2 + 100 * 8) / 1e6, abs=1e-4)


def test_reasoning_tokens_excluded_from_usage_ratio():
    stats = summarize([call(completion=150, reasoning=100, chars=100)])
    assert stats["tokens_per_char"] == pytest.approx(0.5)


def test_pending_calls_do_not_count_as_errors():
    stats = summarize([call(ok=False, error=None)])
    assert stats["error_rate"] is None


def test_usage_inflation_warning():
    assert compare_usage({"tokens_per_char": 0.8}, {"tokens_per_char": 0.5})["status"] == "warn"
    assert compare_usage({"tokens_per_char": 0.52}, {"tokens_per_char": 0.5})["status"] == "ok"
    assert compare_usage({"tokens_per_char": None}, {"tokens_per_char": 0.5})["status"] == "unknown"


def test_later_turns_only_counts_from_second_turn():
    usage = {
        "per_turn": [
            {"prompt_tokens": 1000, "cached_tokens": 900},
            {"prompt_tokens": 1200, "cached_tokens": 1024},
            {"prompt_tokens": 1500, "cached_tokens": 1152},
        ]
    }
    # 第 1 轮的命中可能来自以前跑过同一道题，不算
    assert later_turns(usage) == (2700, 2176)
    assert later_turns({}) == (None, None)
    assert later_turns({"per_turn": [{"prompt_tokens": 10, "cached_tokens": 0}]}) == (None, None)
    # 有一轮没报缓存，整道题不算
    missing = {"per_turn": [{"prompt_tokens": 10}, {"prompt_tokens": 20, "cached_tokens": None}]}
    assert later_turns(missing) == (None, None)


def test_session_cache_rate():
    multi = CallStat(True, 100, 1100, 30, 50, None, 100, None, 2000, 1500)
    other = CallStat(True, 100, 1100, 30, 50, None, 100, None, 1000, 0)
    stats = summarize([call(), multi, other])
    assert stats["session_cache_rate"] == pytest.approx(0.5)
    assert stats["session_cache_jobs"] == 2
    assert summarize([call()])["session_cache_rate"] is None


def test_solve_time_only_counts_code_and_contest():
    def timed(latency, category, ok=True):
        stat = call(ok=ok, latency=latency, error=None if ok else "TIMEOUT")
        stat.category = category
        return stat

    stats = summarize(
        [
            timed(60_000, "code"),
            timed(120_000, "contest"),
            timed(180_000, "code"),
            # 工具题、长上下文题不算做题耗时；失败的调用也不算
            timed(5_000, "tools"),
            timed(2_000, "long_context"),
            timed(999_000, "contest", ok=False),
        ]
    )
    assert stats["solve_p50_ms"] == 120_000
    assert stats["solve_p90_ms"] == pytest.approx(168_000)
    assert summarize([timed(5_000, "tools")])["solve_p50_ms"] is None
