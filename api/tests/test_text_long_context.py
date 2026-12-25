"""长上下文探针：长度档位、草堆生成、判分、有效长度和截断检测，以及截断中转的端到端。"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.orm import TextJob
from app.textbench.adapters.base import ChatResult, Usage
from app.textbench.probes.base import request_from_json, request_to_json
from app.textbench.probes.long_context import (
    LongContextProbe,
    codes_for,
    detect_truncation,
    haystack,
    needles_for,
    summarize,
    target_tokens,
    validate_item,
)
from app.textbench.suite import ProbeItem, get_suite

from .fakes_text import FakeTextRelay, RelayRouter, openai_stream
from .test_text_batches import REF_HOST, TARGET_HOST, create, prompt_of, run_all, setup_channels

PROBE = LongContextProbe()


def model(window: int | None) -> SimpleNamespace:
    return SimpleNamespace(
        upstream_model="m", supports_tools=True, supports_reasoning=False, context_window=window
    )


def item(length, position="middle", **extra) -> ProbeItem:
    label = "max" if length == "max" else f"{length // 1000}k"
    return ProbeItem(
        probe_id=f"long_context/{label}-{position}",
        category="long_context",
        data={"length": length, "position": position, **extra},
    )


def test_target_tokens_respects_window():
    assert target_tokens(item(8000), model(None)) == 8000
    assert target_tokens(item(32000), model(None)) == 32000
    # 没配置上下文长度时按 272K 算
    assert target_tokens(item(128000), model(None)) == 128000
    assert target_tokens(item(250000), model(None)) is None
    assert target_tokens(item("max"), model(None)) == 200000
    # 超过配置上下文长度 90% 的固定档位跳过
    assert target_tokens(item(128000), model(128000)) is None
    assert target_tokens(item(64000), model(128000)) == 64000
    assert target_tokens(item("max"), model(128000)) == 102400
    assert target_tokens(item("max"), model(1_000_000)) == 200000
    assert target_tokens(item("max", cap=50000), model(1_000_000)) == 50000


def test_reasoning_budget_fits_window():
    plain = PROBE.build(item(8000), model(None))
    assert plain.max_tokens == 2048
    thinking = SimpleNamespace(upstream_model="m", context_window=None, supports_reasoning=True)
    assert PROBE.build(item(8000), thinking).max_tokens == 8192
    # 输入加输出不超过窗口：32k 窗口测 max（25.6k）时只剩 6k 左右
    small = SimpleNamespace(upstream_model="m", context_window=32000, supports_reasoning=True)
    assert PROBE.build(item("max"), small).max_tokens == 32000 - 25600 - 1024


def test_haystack_is_deterministic_and_places_needle():
    right, wrong = codes_for("long_context/8k-start")
    assert right != wrong
    text = haystack("long_context/8k-start", "start", 8000)
    assert text == haystack("long_context/8k-start", "start", 8000)
    assert 8000 * 3.5 < len(text) < 8000 * 4.5
    assert text.count(right) == 1 and text.count(wrong) == 1
    assert text.index(right) < len(text) * 0.1 < text.index(wrong)
    end = haystack("long_context/8k-end", "end", 8000)
    right_end, wrong_end = codes_for("long_context/8k-end")
    assert end.index(wrong_end) < end.index(right_end) and end.index(right_end) > len(end) * 0.9


def test_request_stores_placeholder_and_prepare_expands():
    entry = item(32000, "end")
    request = PROBE.build(entry, model(None))
    payload = request_to_json(request)
    # 存库的请求只有占位符，不存几十万字符的长文本
    assert len(str(payload)) < 1000
    assert PROBE.estimate_input_tokens(request) > 32000
    sent = PROBE.prepare(entry, request_from_json(payload))
    content = sent.messages[0].content
    assert "VTP_HAYSTACK" not in content
    assert len(content) > 32000 * 3.5
    assert codes_for(entry.probe_id)[0] in content
    assert content.rstrip().endswith("Reply with the code only.")


def result(text: str, prompt_tokens: int | None = 100) -> ChatResult:
    return ChatResult(content=text, usage=Usage(prompt_tokens=prompt_tokens), finish_reason="stop")


def test_grade():
    entry = item(8000, "start")
    right, wrong = codes_for(entry.probe_id)
    assert PROBE.grade(entry, result(right))[0] == 1.0
    # 大小写、空格、全角破折号都能认出来
    assert PROBE.grade(entry, result(right.lower().replace("-", " – ")))[0] == 1.0
    score, grade = PROBE.grade(entry, result(wrong))
    assert score == 0.0 and grade["distracted"] and not grade["found"]
    # 两个都答上不算对
    assert PROBE.grade(entry, result(f"{right} 或 {wrong}"))[0] == 0.0
    assert grade["length"] == "8k" and grade["position"] == "start"


def test_many_needles_haystack():
    entry = item(8000, "all")
    needles = needles_for(entry.probe_id)
    codes = [c for n in needles for c in (n.code, n.old, n.decoy) if c]
    assert len(codes) == len(set(codes)) == 9
    text = PROBE.prepare(entry, PROBE.build(entry, model(None))).messages[0].content
    assert all(text.count(c) == 1 for c in codes)
    where = {n.key: text.index(n.code) / len(text) for n in needles}
    assert where["start"] < 0.1 < 0.4 < where["middle"] < 0.6 and where["end"] > 0.9
    changed = needles[3]
    assert text.index(changed.old) < text.index(changed.code)
    assert "north, harbor, west, east" in text


def test_grade_many_needles():
    entry = item(8000, "all")
    north, harbor, west, east = needles_for(entry.probe_id)
    lines = [f"{n.name}: {n.code}" for n in (north, harbor, west, east)]
    assert PROBE.grade(entry, result("\n".join(lines)))[0] == 1.0
    # 只给码不写仓库名时按提问顺序对应；说了两遍以最后一遍为准
    bare = " ".join(n.code.lower().replace("-", "–") for n in (north, harbor, west, east))
    assert PROBE.grade(entry, result(bare))[0] == 1.0
    again = "\n".join([f"north: {north.decoy}", *lines])
    assert PROBE.grade(entry, result(again))[0] == 1.0
    wrong = [
        f"north: {north.decoy}",
        f"harbor: {harbor.code} or {west.code}",
        f"west: {west.code}",
        f"east: {east.old}",
    ]
    score, grade = PROBE.grade(entry, result("\n".join(wrong)))
    assert score == 0.25
    assert grade["checks"] == {"start": False, "middle": False, "end": True, "updated": False}
    reasons = " ".join(grade["problems"])
    for text in ("别的仓库", "不止一个", "旧码"):
        assert text in reasons
    assert "没有给出答案" in PROBE.grade(entry, result("不知道"))[1]["problems"][0]


def test_summarize_many_needles():
    def row(length, target, score, checks, **extra):
        return {
            "probe_id": f"long_context/{length}",
            "length": length,
            "position": "all",
            "target": target,
            "score": score,
            "checks": checks,
            "prompt_tokens": target,
            **extra,
        }

    good = dict.fromkeys(("start", "middle", "end"), True)
    out = summarize(
        [
            row("32k", 32000, 0.75, {**good, "updated": False}),
            row("128k", 128000, 0.5, {"start": True, "middle": False, "end": True}),
            row("max", 200000, None, None, error_code="PROVIDER_ERROR"),
        ]
    )
    first, second, last = out["lengths"]
    assert first["positions"] == {"start": 1.0, "middle": 1.0, "end": 1.0, "updated": 0.0}
    # 答成旧码不影响有效长度，中间没找到才影响
    assert out["effective"] == {"length": "32k", "tokens": 32000}
    assert second["rate"] == 0.5
    assert last["errors"] == {"PROVIDER_ERROR": 1}
    assert out["score"] == 62.5
    assert [(i["probe_id"], i["samples"], i["rate"]) for i in out["items"]] == [
        ("long_context/128k", 1, 0.5),
        ("long_context/32k", 1, 0.75),
    ]


def test_validate_item():
    validate_item(item(8000))
    validate_item(item(8000, "all"))
    validate_item(item("max", cap=100000))
    with pytest.raises(ValueError, match="length"):
        validate_item(item(500))
    with pytest.raises(ValueError, match="position"):
        validate_item(item(8000, "top"))


def rows(length, target, tokens, rates, errors=0):
    out = []
    for position, rate in zip(("start", "middle", "end"), rates, strict=True):
        out.append(
            {
                "probe_id": f"long_context/{length}-{position}",
                "length": length,
                "position": position,
                "target": target,
                "score": rate,
                "prompt_tokens": tokens,
            }
        )
    out.extend(
        {
            "probe_id": f"long_context/{length}-start",
            "length": length,
            "position": "start",
            "target": target,
            "score": None,
            "error_code": "INVALID_PARAMS",
        }
        for _ in range(errors)
    )
    return out


def test_summarize_effective_and_no_truncation():
    data = summarize(
        rows("8k", 8000, 7200, [1, 1, 1])
        + rows("32k", 32000, 29000, [1, 1, 1])
        + rows("64k", 64000, 58000, [1, 0, 1])
    )
    assert [g["length"] for g in data["lengths"]] == ["8k", "32k", "64k"]
    assert data["effective"] == {"length": "32k", "tokens": 32000}
    assert data["truncation"] is None
    assert data["score"] == pytest.approx(88.9)
    assert data["lengths"][2]["positions"] == {"start": 1.0, "middle": 0.0, "end": 1.0}


def test_summarize_detects_truncation():
    data = summarize(
        rows("8k", 8000, 7200, [1, 1, 1])
        + rows("32k", 32000, 16000, [0, 1, 1])
        + rows("64k", 64000, 16000, [0, 0, 1])
    )
    assert data["truncation"]["length"] == "32k"
    assert data["truncation"]["expected_tokens"] == 28800
    assert data["effective"] == {"length": "8k", "tokens": 8000}


def test_summarize_errors_block_effective():
    data = summarize(rows("8k", 8000, 7200, [1, 1, 1]) + rows("32k", 32000, None, [1, 1, 1], 1))
    assert data["lengths"][1]["errors"] == {"INVALID_PARAMS": 1}
    assert data["effective"]["length"] == "8k"
    # 没报用量时无法检测截断
    assert data["truncation"] is None


def test_detect_truncation_needs_two_lengths():
    assert detect_truncation([{"length": "8k", "ratio": 0.9, "target_tokens": 8000}]) is None


def test_default_suite_tiers():
    suite = get_suite("default")
    quick = [i.probe_id for i, _ in suite.select("quick") if i.category == "long_context"]
    assert quick == ["long_context/32k"]
    full = [i for i, _ in suite.select("full") if i.category == "long_context"]
    assert [i.data["position"] for i in full] == ["all"] * 3


# ---------------- 端到端：会截断输入的中转 ----------------

NEEDLE = re.compile(r"north warehouse is (NW-\d{4}-[A-Z]{2})")


def needle_responder(*, keep_chars: int | None):
    """模拟模型：在（可能被截短的）输入里找北仓门禁码。keep_chars 表示中转只保留末尾这么多字符。"""

    def respond(body: dict):
        prompt = prompt_of(body)
        if keep_chars is not None:
            prompt = prompt[-keep_chars:]
        match = NEEDLE.search(prompt)
        usage = {"prompt_tokens": len(prompt) // 4, "completion_tokens": 8}
        text = match.group(1) if match else "I could not find it."
        return 200, openai_stream(text, model=body["model"], usage=usage)

    return respond


async def test_truncating_relay_is_detected(admin_client, session):
    root = Path(settings.data_dir) / "suites" / "long-mini"
    root.mkdir(parents=True, exist_ok=True)
    lines = ["items:"]
    for length in (2000, 8000, 16000):
        for position in ("start", "middle", "end"):
            lines.append(
                f"  - {{id: {length // 1000}k-{position}, length: {length}, "
                f"position: {position}, type: {position}}}"
            )
    (root / "long_context.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "suite.yaml").write_text(
        "name: 长上下文\ntiers:\n  quick:\n    categories:\n"
        "      long_context: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    try:
        ids = await setup_channels(admin_client)
        resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="long-mini")
        assert resp.status_code == 201, resp.text
        assert resp.json()["job_count"] == 2 * 9
        batch_id = resp.json()["batch_id"]
        ref = FakeTextRelay(responder=needle_responder(keep_chars=None))
        router = RelayRouter(
            {
                REF_HOST: ref,
                TARGET_HOST: FakeTextRelay(responder=needle_responder(keep_chars=20000)),
            }
        )
        await run_all(router, session)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    jobs = (await session.scalars(select(TextJob).where(TextJob.batch_id == batch_id))).all()
    assert all(j.status == "succeeded" for j in jobs)
    # 发出去的是完整长文本，库里只存占位符
    assert max(len(b["messages"][-1]["content"]) for b in ref.bodies()) > 16000 * 3.5
    assert all(len(str(j.request_json)) < 1000 for j in jobs)

    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    long = {c["provider_model_id"]: c["long_context"] for c in report["channels"]}
    good, bad = long[ids["ref"]], long[ids["target"]]
    assert good["score"] == 100.0
    assert good["effective"]["length"] == "16k"
    assert good["truncation"] is None
    assert bad["truncation"]["length"] == "8k"
    assert bad["truncation"]["prompt_tokens"] < bad["truncation"]["expected_tokens"]
    assert bad["effective"]["length"] == "2k"
    by_length = {g["length"]: g for g in bad["lengths"]}
    assert by_length["16k"]["positions"]["start"] == 0.0
    assert by_length["16k"]["positions"]["end"] == 1.0
