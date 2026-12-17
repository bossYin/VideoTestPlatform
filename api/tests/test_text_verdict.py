"""真伪校验：判定规则的单元测试，以及「正常 / 被替换 / 被截断 / 降智」四种模拟中转的端到端判定。"""

from __future__ import annotations

import itertools
import re
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.orm import TextScore
from app.textbench.suite import BUILTIN_DIR
from app.textbench.verdict import decide, pool

from .fakes_text import API_KEY, FakeTextRelay, RelayRouter, openai_stream
from .test_text_batches import TOOL_ITEMS, create, prompt_of, run_all, tools_responder

# ---------------- 规则 ----------------


def rates(n: int, value: float = 1.0, low: int = 0) -> dict[str, float]:
    """n 道题，前 low 道通过率为 0，其余为 value。"""
    return {f"q{i}": (0.0 if i < low else value) for i in range(n)}


GOOD = {"code": rates(20), "tools": rates(12), "long_context": rates(12)}


def run(target, *, level="A", fp=None, truncation=None, baseline=GOOD):
    return decide(
        target_rates=target,
        baseline_rates=baseline,
        level=level,
        baseline_label="原厂",
        fingerprint=fp,
        truncation=truncation,
    )


def test_consistent():
    result = run(GOOD, fp={"tokenizer": {"status": "match"}})
    assert result["verdict"] == "consistent"
    assert result["label"] == "和原厂一致"
    assert all(c["status"] == "ok" for c in result["categories"].values())
    assert any("分词指纹一致" in line for line in result["evidence"])


def test_replaced_wins_over_everything():
    result = run(GOOD, fp={"tokenizer": {"status": "mismatch"}}, truncation={"length": "8k"})
    assert result["verdict"] == "replaced"


def test_truncated():
    trunc = {"length": "32k", "expected_tokens": 32000, "prompt_tokens": 15000}
    result = run(GOOD, truncation=trunc)
    assert result["verdict"] == "truncated"
    assert any("32k" in line and "15000" in line for line in result["evidence"])


def test_degraded_needs_two_categories():
    weak = {**GOOD, "code": rates(20, low=10), "tools": rates(12, low=8)}
    result = run(weak, fp={"tokenizer": {"status": "match"}})
    assert result["verdict"] == "degraded"
    assert result["categories"]["code"]["status"] == "lower"
    assert any("量化版或蒸馏版" in line for line in result["evidence"])

    one = {**GOOD, "code": rates(20, low=10)}
    assert run(one)["verdict"] == "suspicious"


def test_small_drop_is_not_lower():
    # 20 道题错 2 道：差 10 分，不到 15 分，不算显著偏低
    slight = {**GOOD, "code": rates(20, low=2)}
    result = run(slight)
    assert result["categories"]["code"]["status"] == "ok"
    assert result["verdict"] == "consistent"


def test_flags_make_suspicious():
    result = run(GOOD, fp={"tokenizer": {"status": "offset"}, "reasoning": {"status": "stripped"}})
    assert result["verdict"] == "suspicious"
    assert len([line for line in result["evidence"] if "可能" in line]) == 2


def test_insufficient_samples_unknown():
    few = {"tools": rates(6)}
    result = run(few, baseline={"tools": rates(6)})
    assert result["categories"]["tools"]["status"] == "insufficient"
    assert result["verdict"] == "unknown"


def test_cross_reference_is_capped():
    weak = {**GOOD, "code": rates(20, low=10), "tools": rates(12, low=8)}
    result = run(weak, level="D")
    assert result["verdict"] == "suspicious"
    assert any("D 级" in line for line in result["evidence"])
    assert run(GOOD, level="D")["verdict"] == "unknown"
    # D 级不看分词指纹
    assert run(GOOD, level="D", fp={"tokenizer": {"status": "mismatch"}})["verdict"] == "unknown"


def test_pool_averages_items():
    assert pool([{"a": 1.0, "b": 0.0}, {"a": 0.0}]) == {"a": 0.5, "b": 0.0}


# ---------------- 端到端 ----------------

SUITE = "verdict-mini"
CANONICAL = "deepseek-v3"
NEEDLE = re.compile(r"north warehouse is (NW-\d{4}-[A-Z]{2})")


@pytest.fixture
def verdict_suite():
    root = Path(settings.data_dir) / "suites" / SUITE
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy(BUILTIN_DIR / "default" / "fingerprint.yaml", root / "fingerprint.yaml")
    shutil.copy(BUILTIN_DIR / "default" / "tools.yaml", root / "tools.yaml")
    lines = ["items:"]
    for length in (2000, 4000, 8000, 12000):
        for position in ("start", "middle", "end"):
            lines.append(
                f"  - {{id: {length // 1000}k-{position}, length: {length}, "
                f"position: {position}, type: {position}}}"
            )
    (root / "long_context.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "suite.yaml").write_text(
        "name: 真伪\ntiers:\n  full:\n    categories:\n"
        "      fingerprint: {count: all, samples: 1}\n"
        "      tools: {count: all, samples: 1}\n"
        "      long_context: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    yield
    shutil.rmtree(root, ignore_errors=True)


def agent(*, token_ratio: float = 1.0, tools_ok: bool = True, keep_chars=None, finds=True):
    """模拟中转：指纹题按字符数报 token（乘以 token_ratio 模拟别家分词器）、工具题、大海捞针。"""
    tools = tools_responder(correct=tools_ok)
    counter = itertools.count()

    def respond(body: dict):
        first = next(m["content"] for m in body["messages"] if m["role"] == "user")
        if first in TOOL_ITEMS:
            return tools(body)
        prompt = prompt_of(body)
        if "warehouse" in prompt:
            if keep_chars is not None:
                prompt = prompt[-keep_chars:]
            match = NEEDLE.search(prompt) if finds else None
            usage = {"prompt_tokens": len(prompt) // 4, "completion_tokens": 8}
            return 200, openai_stream(
                match.group(1) if match else "I could not find it.",
                model=body["model"],
                usage=usage,
            )
        usage = {"prompt_tokens": int(len(prompt) * token_ratio), "completion_tokens": 5}
        return 200, openai_stream(f"故事 {next(counter)}", model=body["model"], usage=usage)

    return respond


async def add_channel(client, key: str, *, reference: bool = False) -> int:
    resp = await client.post(
        "/api/providers",
        json={
            "name": f"中转 {key}",
            "protocol": "openai_chat",
            "base_url": f"https://{key}.test",
            "api_key": API_KEY,
            "concurrency": 4,
        },
    )
    assert resp.status_code == 201, resp.text
    model = {
        "alias": f"ds-{key}",
        "upstream_model": "deepseek-chat",
        "canonical_model": CANONICAL,
        "price_input": 2,
        "price_output": 8,
        "context_window": 64000,
    }
    if reference:
        model.update(is_reference=True, reference_tier="A")
    resp = await client.post(f"/api/providers/{resp.json()['id']}/models", json=model)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


RELAYS = {
    "official": agent(),
    "normal": agent(),
    "replaced": agent(token_ratio=1.6),
    "truncated": agent(keep_chars=20000),
    "degraded": agent(tools_ok=False, finds=False),
    "normal2": agent(),
}


def router() -> RelayRouter:
    return RelayRouter({f"{k}.test": FakeTextRelay(responder=v) for k, v in RELAYS.items()})


async def run_batch(client, session, model_ids: list[int]) -> dict:
    resp = await create(client, model_ids, suite_id=SUITE, tier="full")
    assert resp.status_code == 201, resp.text
    await run_all(router(), session, max_rounds=2000)
    report = (await client.get(f"/api/text/batches/{resp.json()['batch_id']}")).json()
    assert report["status"] == "done"
    return report


async def test_four_cases_against_stored_baseline(admin_client, session, verdict_suite):
    ids = {"official": await add_channel(admin_client, "official", reference=True)}
    for key in ("normal", "replaced", "truncated", "degraded"):
        ids[key] = await add_channel(admin_client, key)

    # 第一步：原厂单独跑一次，存下基准
    first = await run_batch(admin_client, session, [ids["official"]])
    official = first["channels"][0]
    assert official["is_reference"] and official["verdict"] is None
    baseline = await session.scalar(
        select(TextScore).where(TextScore.provider_model_id == ids["official"])
    )
    assert baseline.is_reference
    assert baseline.scores_json["fingerprint"]["observations"]

    # 第二步：四个中转只跑它们自己，和库里的原厂基准比较
    report = await run_batch(
        admin_client, session, [ids[k] for k in ("normal", "replaced", "truncated", "degraded")]
    )
    channels = {c["provider_model_id"]: c for c in report["channels"]}
    expected = {
        "normal": "consistent",
        "replaced": "replaced",
        "truncated": "truncated",
        "degraded": "degraded",
    }
    got = {key: channels[ids[key]]["verdict"]["verdict"] for key in expected}
    assert got == expected, {k: channels[ids[k]]["verdict"]["evidence"] for k in expected}

    normal = channels[ids["normal"]]
    assert normal["compared_with"]["source"] == "stored"
    assert normal["compared_with"]["tier"] == "A"
    assert normal["fingerprint"]["tokenizer"]["status"] == "match"
    assert channels[ids["replaced"]]["fingerprint"]["tokenizer"]["status"] == "mismatch"
    assert normal["vs_reference"]["tools"]["direction"] == "same"
    assert channels[ids["degraded"]]["vs_reference"]["tools"]["direction"] == "lower"

    rows = {
        r.provider_model_id: r
        for r in await session.scalars(select(TextScore).where(TextScore.batch_id == report["id"]))
    }
    assert rows[ids["degraded"]].verdict == "degraded"
    assert rows[ids["degraded"]].verdict_ref_id == baseline.id
    assert rows[ids["degraded"]].evidence_json["level"] == "A"

    # 再打开报告，结论不变（以写入的为准）
    again = (await admin_client.get(f"/api/text/batches/{report['id']}")).json()
    assert {c["provider_model_id"]: c["verdict"]["verdict"] for c in again["channels"]} == {
        ids[k]: v for k, v in expected.items()
    }


async def test_cross_check_without_reference(admin_client, session, verdict_suite):
    ids = {key: await add_channel(admin_client, key) for key in ("normal", "normal2", "degraded")}
    report = await run_batch(admin_client, session, list(ids.values()))
    channels = {c["provider_model_id"]: c for c in report["channels"]}
    degraded = channels[ids["degraded"]]["verdict"]
    assert degraded["level"] == "D"
    # 交叉对比可信度不够，最多到「可疑」
    assert degraded["verdict"] == "suspicious"
    assert channels[ids["normal"]]["verdict"]["verdict"] == "unknown"
    assert channels[ids["normal"]]["compared_with"] is None


async def test_reference_in_batch(admin_client, session, verdict_suite):
    ids = {
        "official": await add_channel(admin_client, "official", reference=True),
        "degraded": await add_channel(admin_client, "degraded"),
    }
    report = await run_batch(admin_client, session, list(ids.values()))
    channels = {c["provider_model_id"]: c for c in report["channels"]}
    assert channels[ids["degraded"]]["compared_with"]["source"] == "batch"
    assert channels[ids["degraded"]]["verdict"]["verdict"] == "degraded"
    rows = {
        r.provider_model_id: r
        for r in await session.scalars(select(TextScore).where(TextScore.batch_id == report["id"]))
    }
    assert rows[ids["degraded"]].verdict_ref_id == rows[ids["official"]].id


def test_cache_not_flagged_when_baseline_also_repeats():
    fp = {"tokenizer": {"status": "match"}, "cache": {"status": "suspect"}}
    assert run(GOOD, fp=fp)["verdict"] == "suspicious"
    result = decide(
        target_rates=GOOD,
        baseline_rates=GOOD,
        level="A",
        baseline_label="原厂",
        fingerprint=fp,
        baseline_cache=True,
    )
    assert result["verdict"] == "consistent"
