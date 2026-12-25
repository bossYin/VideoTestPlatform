"""挑题测、计分题标识，以及榜单的历史趋势。"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.orm import Batch, TextJob, TextScore
from app.textbench.suite import SuiteError, get_suite

from .test_text_batches import create, setup_channels

SUITE = "trend-mini"
CODE = """items:
  - id: add
    type: spec
    title: {title}
    prompt: {prompt}
    entry: add
    tests: ["assert add(1, 2) == 3"]
"""


@pytest.fixture
def suite_dir():
    root = Path(settings.data_dir) / "suites" / SUITE
    root.mkdir(parents=True, exist_ok=True)

    def write(prompt="写函数 add", title="加法", probe="只回复好"):
        code = CODE.format(prompt=prompt, title=title)
        (root / "code.yaml").write_text(code, encoding="utf-8")
        (root / "fingerprint.yaml").write_text(
            f"items:\n  - {{id: tok, kind: tokenizer, prompt: {probe}}}\n", encoding="utf-8"
        )
        (root / "suite.yaml").write_text(
            "name: 趋势\ntiers:\n  full:\n    categories:\n"
            "      code: {count: all, samples: 2}\n      fingerprint: {count: all, samples: 1}\n",
            encoding="utf-8",
        )
        return get_suite(SUITE)

    write()
    yield write
    shutil.rmtree(root, ignore_errors=True)


def test_scored_hash_ignores_unscored_changes(suite_dir):
    base = get_suite(SUITE)
    renamed = suite_dir(title="两数相加", probe="只回复是")
    assert renamed.version != base.version
    assert renamed.scored_hash() == base.scored_hash()
    assert suite_dir(prompt="写函数 add，要支持负数").scored_hash() != base.scored_hash()


async def test_picked_batch(admin_client, session, suite_dir):
    ids = await setup_channels(admin_client)
    probes = (await admin_client.get(f"/api/text/suites/{SUITE}/probes")).json()
    assert [(p["probe_id"], p["samples"], p["full"]) for p in probes] == [
        ("fingerprint/tok", 1, True),
        ("code/add", 2, True),
    ]
    assert "prompt" not in probes[1] and "tests" not in probes[1]
    assert (await admin_client.get("/api/text/suites/none/probes")).status_code == 404

    async def pick(**extra):
        body = {"suite_id": SUITE, "tier": "picked", **extra}
        return await create(admin_client, [ids["target"]], **body)

    assert "至少选择一道题" in (await pick()).json()["error"]["message"]
    assert "没有这些题" in (await pick(probe_ids=["code/x"])).json()["error"]["message"]
    wrong = await pick(tier="full", probe_ids=["code/add"])
    assert "挑题测" in wrong.json()["error"]["message"]
    resp = await pick(probe_ids=["code/add", "code/add"])
    assert resp.status_code == 201, resp.text
    jobs = (
        await session.scalars(select(TextJob).where(TextJob.batch_id == resp.json()["batch_id"]))
    ).all()
    assert [j.probe_id for j in jobs] == ["code/add"] * 2
    with pytest.raises(SuiteError):
        get_suite(SUITE).pick(["code/none"])


async def test_timeline_marks_revisions(admin_client, session, suite_dir):
    ids = await setup_channels(admin_client)
    now = datetime.now(UTC)

    async def tested(n, model, days_ago, version, scored_hash=None, tier="full", effort="", rate=1):
        at = now - timedelta(days=days_ago)
        stats = {"scored_hash": scored_hash} if scored_hash else {}
        session.add(
            Batch(
                id=f"tb{n}",
                name=f"第 {n} 次",
                created_by=1,
                status="done",
                modality="text",
                suite_id=SUITE,
                suite_version=version,
                tier=tier,
                stats_json=stats,
                created_at=at,
            )
        )
        await session.flush()
        session.add(
            TextScore(
                id=f"ts{n}",
                batch_id=f"tb{n}",
                provider_model_id=ids[model],
                canonical_model="deepseek-v3" if model == "target" else "other",
                suite_id=SUITE,
                suite_version=version,
                tier=tier,
                scores_json={"code": {"score": rate * 100, "items": 1, "rates": {"code/a": rate}}},
                perf_json={"reasoning_effort": effort},
                created_at=at,
            )
        )
        await session.commit()

    async def get(**params):
        query = {"suite_id": SUITE, **params}
        resp = await admin_client.get("/api/text/leaderboard/timeline", params=query)
        assert resp.status_code == 200, resp.text
        return resp.json()

    assert (await get())["series"] == []
    current = get_suite(SUITE)
    await tested(1, "target", 100, "v1")
    await tested(2, "target", 50, "v1")
    await tested(3, "target", 40, "v2", "h2")
    await tested(4, "target", 30, "v3", "h2", effort="high")
    await tested(5, "ref", 20, current.version)
    await tested(6, "target", 10, current.version, current.scored_hash(), rate=0)
    await tested(7, "target", 5, current.version, tier="picked")

    data = await get()
    assert data["selected"] == "deepseek-v3" and data["models"] == ["deepseek-v3", "other"]
    # v2 到 v3 只改了不计分的内容，不算改题；同一版本没记标识的批次按记过的算
    assert [r["no"] for r in data["revisions"]] == [1, 2]
    lines = {s["reasoning_effort"]: s["points"] for s in data["series"]}
    assert [(p["batch_id"], p["revision"]) for p in lines[""]] == [
        ("tb2", 0),
        ("tb3", 1),
        ("tb6", 2),
    ]
    assert [p["revision"] for p in lines["high"]] == [1]
    assert lines[""][0]["composite"]["score"] == 100
    assert len((await get(days=0))["series"][0]["points"]) == 4
    assert {s["canonical_model"] for s in (await get(canonical_model="__all__"))["series"]} == {
        "deepseek-v3",
        "other",
    }
    bad = await admin_client.get("/api/text/leaderboard/timeline", params={"days": 7})
    assert bad.status_code == 422

    # 改了计分题还没测过，也标出来；只改指纹题不标
    suite_dir(probe="只回复是")
    assert len((await get())["revisions"]) == 2
    suite_dir(prompt="换个题面")
    assert len((await get())["revisions"]) == 3
