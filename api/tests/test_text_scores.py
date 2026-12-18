"""能力分端到端：强弱通道的排序、梯队、显著性，以及批次结束时写入的榜单成绩。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.orm import TextScore
from app.textbench.suite import BUILTIN_DIR

from .fakes_text import API_KEY, FakeTextRelay, RelayRouter
from .test_text_batches import (
    REF_HOST,
    TARGET_HOST,
    create,
    run_all,
    setup_channels,
    tools_responder,
)

TWIN_HOST = "twin.test"
SUITE = "tools-rank"


@pytest.fixture
def tools_suite():
    root = Path(settings.data_dir) / "suites" / SUITE
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy(BUILTIN_DIR / "default" / "tools.yaml", root / "tools.yaml")
    (root / "suite.yaml").write_text(
        "name: 工具排名\ntiers:\n  full:\n    categories:\n      tools: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    yield
    shutil.rmtree(root, ignore_errors=True)


async def add_twin(client) -> int:
    """再加一个和参照一样强的中转通道。"""
    resp = await client.post(
        "/api/providers",
        json={
            "name": "平台 twin",
            "protocol": "openai_chat",
            "base_url": f"https://{TWIN_HOST}",
            "api_key": API_KEY,
            "concurrency": 2,
        },
    )
    model = {
        "alias": "ds-twin",
        "upstream_model": "deepseek-chat",
        "canonical_model": "deepseek-v3",
    }
    resp = await client.post(f"/api/providers/{resp.json()['id']}/models", json=model)
    return resp.json()["id"]


async def test_ranking_tiers_and_saved_scores(admin_client, session, tools_suite):
    ids = await setup_channels(admin_client)
    twin = await add_twin(admin_client)
    resp = await create(
        admin_client, [ids["target"], twin, ids["ref"]], suite_id=SUITE, tier="full"
    )
    assert resp.status_code == 201, resp.text
    batch_id = resp.json()["batch_id"]
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=tools_responder(correct=True)),
            TWIN_HOST: FakeTextRelay(responder=tools_responder(correct=True)),
            TARGET_HOST: FakeTextRelay(responder=tools_responder(correct=False)),
        }
    )
    await run_all(router, session)

    # worker 在批次结束时就写好了成绩，不用等人打开报告
    rows = (await session.scalars(select(TextScore).where(TextScore.batch_id == batch_id))).all()
    by_model = {r.provider_model_id: r for r in rows}
    assert set(by_model) == {ids["ref"], ids["target"], twin}
    ref = by_model[ids["ref"]]
    assert ref.is_reference and ref.canonical_model == "deepseek-v3"
    assert (ref.suite_id, ref.tier) == (SUITE, "full")
    assert ref.scores_json["tools"]["score"] == 100.0
    assert len(ref.scores_json["tools"]["rates"]) == 10
    assert by_model[ids["target"]].scores_json["tools"]["score"] == 0.0
    assert by_model[ids["target"]].perf_json["cost_per_item"] > 0

    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    ranking = report["comparison"]["tools"]["ranking"]
    tiers = {int(r["key"]): r["tier"] for r in ranking}
    assert tiers == {ids["ref"]: 1, twin: 1, ids["target"]: 2}
    assert int(ranking[-1]["key"]) == ids["target"] and ranking[-1]["rank"] == 3
    assert ranking[-1]["vs_leader"]["direction"] == "lower"
    assert len(report["comparison"]["tools"]["pairs"]) == 3

    channels = {c["provider_model_id"]: c for c in report["channels"]}
    assert channels[ids["ref"]]["vs_reference"] is None
    target_vs = channels[ids["target"]]["vs_reference"]["tools"]
    assert target_vs["significant"] and target_vs["diff"] == -100.0
    assert channels[twin]["vs_reference"]["tools"]["direction"] == "same"
    # 置信区间：全对的通道区间就是 [100, 100]
    assert channels[ids["ref"]]["tools"]["ci"] == [100.0, 100.0]
    # 综合得分表：只有工具题时综合分就是工具分；和原厂比较综合分
    assert report["weights"] == {"tools": 1.0}
    assert channels[ids["ref"]]["composite"]["score"] == 100.0
    assert channels[ids["target"]]["composite"]["score"] == 0.0
    assert channels[ids["ref"]]["vs_reference_composite"] is None
    assert channels[ids["target"]]["vs_reference_composite"]["direction"] == "lower"

    # 再次打开报告不会重复写成绩
    await admin_client.get(f"/api/text/batches/{batch_id}")
    count = len(
        (await session.scalars(select(TextScore).where(TextScore.batch_id == batch_id))).all()
    )
    assert count == 3


async def test_running_batch_has_no_comparison(admin_client, session, tools_suite):
    ids = await setup_channels(admin_client)
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id=SUITE, tier="full")
    report = (await admin_client.get(f"/api/text/batches/{resp.json()['batch_id']}")).json()
    assert report["status"] == "running"
    assert report["comparison"] is None
    rows = (await session.scalars(select(TextScore))).all()
    assert rows == []
