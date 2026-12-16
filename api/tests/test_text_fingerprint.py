"""指纹探针：建请求、特征提取、与参照比较的各种情况。"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.textbench.adapters.base import ChatRequest, ChatResult, Message, Tool, ToolCall, Usage
from app.textbench.probes.base import request_from_json, request_to_json
from app.textbench.probes.fingerprint import FingerprintProbe, Observation, compare
from app.textbench.suite import ProbeItem, get_suite


@dataclass
class FakeModel:
    upstream_model: str = "deepseek-chat"
    supports_tools: bool = True
    supports_reasoning: bool = False
    context_window: int | None = None


probe = FingerprintProbe()


def item(kind: str, **data) -> ProbeItem:
    return ProbeItem(
        f"fingerprint/{kind}", "fingerprint", {"id": kind, "kind": kind, "prompt": "p", **data}
    )


def tok(probe_id: str, n: int | None) -> Observation:
    return Observation(probe_id, 0, True, {"kind": "tokenizer", "prompt_tokens": n}, "m")


def channel(*counts: int | None) -> list[Observation]:
    return [tok(f"fingerprint/t{i}", n) for i, n in enumerate(counts)]


def test_build_requests_follow_item_kind():
    tokenizer = probe.build(item("tokenizer"), FakeModel())
    assert tokenizer.max_tokens == 16 and tokenizer.temperature == 0
    assert probe.build(item("reasoning"), FakeModel()) is None
    reasoning = probe.build(item("reasoning"), FakeModel(supports_reasoning=True))
    assert reasoning.reasoning is True
    cache = probe.build(item("cache", temperature=1.0, max_tokens=256), FakeModel())
    assert (cache.temperature, cache.max_tokens) == (1.0, 256)
    with pytest.raises(ValueError):
        probe.build(item("weird"), FakeModel())


def test_all_default_suite_items_build():
    for it in get_suite("default").items["fingerprint"]:
        probe.build(it, FakeModel(supports_reasoning=True))


def test_grade_extracts_features():
    result = ChatResult(content=" 好 ", reasoning="想", usage=Usage(prompt_tokens=12))
    score, grade = probe.grade(item("tokenizer"), result)
    assert score is None
    assert grade["prompt_tokens"] == 12
    assert grade["has_reasoning"] is True
    assert len(grade["content_hash"]) == 16


def test_request_json_round_trip():
    req = ChatRequest(
        model="m",
        system="s",
        messages=[
            Message("user", "q"),
            Message("assistant", "", tool_calls=[ToolCall("f", {"a": 1}, '{"a":1}', "c1")]),
            Message("tool", "r", tool_call_id="c1"),
        ],
        tools=[Tool("f", "d", {"type": "object"})],
        temperature=0,
    )
    assert request_from_json(request_to_json(req)) == req


@pytest.mark.parametrize(
    ("target", "reference", "status"),
    [
        ((10, 20, 30), (10, 20, 30), "match"),
        ((15, 25, 35), (10, 20, 30), "offset"),
        ((11, 19, 33), (10, 20, 30), "mismatch"),
        ((10, None, 30), (10, 20, 30), "unknown"),
    ],
)
def test_tokenizer_comparison(target, reference, status):
    report = compare(channel(*target), channel(*reference), configured_model="m")
    assert report["tokenizer"]["status"] == status


def test_offset_mentions_injection_and_protocol_caveat():
    report = compare(channel(15, 25), channel(10, 20), configured_model="m", same_protocol=False)
    tokenizer = report["tokenizer"]
    assert tokenizer["offset"] == 5
    assert "注入" in tokenizer["note"] and "协议" in tokenizer["note"]
    assert report["level"] == "warn"


def test_mismatch_is_bad_and_no_reference_is_recorded():
    assert compare(channel(1, 2), channel(1, 3), configured_model="m")["level"] == "bad"
    alone = compare(channel(1, 2), None, configured_model="m")
    assert alone["tokenizer"]["status"] == "no_reference"
    assert alone["level"] == "ok"


def reasoning_obs(has: bool) -> list[Observation]:
    return [Observation("fingerprint/r", 0, True, {"kind": "reasoning", "has_reasoning": has}, "m")]


def test_reasoning_stripped_when_reference_thinks():
    report = compare(reasoning_obs(False), reasoning_obs(True), configured_model="m")
    assert report["reasoning"]["status"] == "stripped"
    assert report["level"] == "bad"
    assert (
        compare(reasoning_obs(True), reasoning_obs(True), configured_model="m")["reasoning"][
            "status"
        ]
        == "ok"
    )
    assert compare([], None, configured_model="m")["reasoning"]["status"] == "skipped"


def cache_obs(*hashes: str) -> list[Observation]:
    return [
        Observation("fingerprint/c", i, True, {"kind": "cache", "content_hash": h}, "m")
        for i, h in enumerate(hashes)
    ]


def test_cache_detection():
    assert (
        compare(cache_obs("a", "a", "a"), None, configured_model="m")["cache"]["status"]
        == "suspect"
    )
    assert compare(cache_obs("a", "b", "a"), None, configured_model="m")["cache"]["status"] == "ok"
    assert compare(cache_obs("a"), None, configured_model="m")["cache"]["status"] == "unknown"


def test_model_name_rewrite_is_info_only():
    obs = [
        Observation("fingerprint/t", 0, True, {"kind": "tokenizer", "prompt_tokens": 1}, "gpt-x")
    ]
    report = compare(obs, None, configured_model="deepseek-chat")
    assert report["model_name"]["status"] == "different"
    assert report["level"] == "info"
