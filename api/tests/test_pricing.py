from __future__ import annotations

import pytest

from app.services.pricing import estimate_tokens, unit_cost


def test_estimate_tokens_matches_measured_seedance_720p_5s():
    # 实测 720p 5s 上游回报 108900 token，公式应在 1% 以内
    tokens = estimate_tokens("720p", 5)
    assert tokens == 108000
    assert abs(tokens - 108900) / 108900 < 0.01


def test_estimate_tokens_unknown_resolution_falls_back_to_720p():
    assert estimate_tokens("", 5) == estimate_tokens("720p", 5)
    assert estimate_tokens("4k", 5) == estimate_tokens("720p", 5)


def test_estimate_tokens_scales_with_duration_and_resolution():
    assert estimate_tokens("720p", 10) == 2 * estimate_tokens("720p", 5)
    assert estimate_tokens("1080p", 5) > estimate_tokens("720p", 5) > estimate_tokens("480p", 5)


@pytest.mark.parametrize(
    ("price", "unit", "duration", "resolution", "expected"),
    [
        (2.0, "run", 10, "720p", 2.0),
        (0.5, "second", 10, "720p", 5.0),
        (15.0, "token", 5, "720p", 15.0 * 108000 / 1_000_000),
        (3.0, "unknown-unit", 5, "720p", 3.0),
    ],
)
def test_unit_cost(price, unit, duration, resolution, expected):
    assert unit_cost(price, unit, duration, resolution) == pytest.approx(expected)
