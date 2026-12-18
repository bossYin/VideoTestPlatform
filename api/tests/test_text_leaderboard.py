"""长期榜单：新通道只跑自己就能上榜、排名和梯队、和原厂的差距、两两比较、历史成绩。"""

from __future__ import annotations

import pytest

from .test_text_verdict import SUITE, add_channel, run_batch, verdict_suite  # noqa: F401


async def test_new_channel_joins_leaderboard(admin_client, session, verdict_suite):  # noqa: F811
    ids = {"official": await add_channel(admin_client, "official", reference=True)}
    for key in ("normal", "degraded", "normal2"):
        ids[key] = await add_channel(admin_client, key)

    empty = (await admin_client.get(f"/api/text/leaderboard?suite_id={SUITE}")).json()
    assert empty["rows"] == [] and empty["version"] is None

    await run_batch(admin_client, session, [ids["official"]])
    await run_batch(admin_client, session, [ids["normal"], ids["degraded"]])
    # 新接入的通道只跑它自己
    await run_batch(admin_client, session, [ids["normal2"]])

    board = (await admin_client.get(f"/api/text/leaderboard?suite_id={SUITE}")).json()
    assert board["tier"] == "full"
    assert len(board["versions"]) == 1 and board["versions"][0]["channels"] == 4
    rows = {r["provider_model_id"]: r for r in board["rows"]}
    assert set(rows) == set(ids.values())

    official = rows[ids["official"]]
    assert official["is_reference"] and official["reference_tier"] == "A"
    assert official["vs_reference"] is None and official["verdict"] is None
    assert rows[ids["normal2"]]["verdict"] == "consistent"
    assert rows[ids["normal2"]]["vs_reference"]["tools"]["direction"] == "same"
    degraded = rows[ids["degraded"]]
    assert degraded["verdict"] == "degraded" and degraded["verdict_label"] == "降智"
    assert degraded["verdict_evidence"]
    assert degraded["vs_reference"]["tools"]["direction"] == "lower"
    assert degraded["categories"]["tools"]["score"] == 0.0
    assert official["categories"]["tools"]["ci"] == [100.0, 100.0]
    assert official["perf"]["cost_per_item"] > 0
    assert not official["stale"] and official["runs"] == 1

    tiers = {int(r["key"]): r["tier"] for r in board["rankings"]["tools"]}
    assert tiers[ids["degraded"]] == 2
    assert {tiers[ids[k]] for k in ("official", "normal", "normal2")} == {1}

    # 综合分：这张榜没有代码题，工具调用和长上下文按 30 : 10 归一
    assert board["weights"] == pytest.approx({"tools": 0.75, "long_context": 0.25})
    assert official["composite"]["score"] == 100.0 and official["composite"]["missing"] == []
    assert degraded["composite"]["score"] < official["composite"]["score"]
    assert degraded["vs_reference"]["overall"]["direction"] == "lower"
    overall = {int(r["key"]): r for r in board["rankings"]["overall"]}
    assert overall[ids["degraded"]]["tier"] == 2
    # 行按综合分从高到低
    scores = [r["composite"]["score"] for r in board["rows"]]
    assert scores == sorted(scores, reverse=True)

    # 任选两条成绩比较
    a, b = rows[ids["normal"]]["score_id"], rows[ids["degraded"]]["score_id"]
    result = (await admin_client.get(f"/api/text/leaderboard/compare?a={a}&b={b}")).json()
    assert result["categories"]["tools"]["direction"] == "higher"
    assert result["categories"]["tools"]["significant"]
    assert result["categories"]["overall"]["direction"] == "higher"
    missing = await admin_client.get(f"/api/text/leaderboard/compare?a={a}&b=ts_nope")
    assert missing.status_code == 404

    # 同一通道再跑一次：榜单显示最近一次，历史里两条
    await run_batch(admin_client, session, [ids["normal"]])
    board = (await admin_client.get(f"/api/text/leaderboard?suite_id={SUITE}")).json()
    normal = next(r for r in board["rows"] if r["provider_model_id"] == ids["normal"])
    assert normal["runs"] == 2
    history = (
        await admin_client.get(
            "/api/text/leaderboard/history",
            params={
                "provider_model_id": ids["normal"],
                "suite_id": SUITE,
                "version": board["version"],
            },
        )
    ).json()
    assert len(history) == 2
    assert history[0]["score_id"] == normal["score_id"]

    # 新建测评页能看到各通道已有的成绩
    groups = (await admin_client.get("/api/text/targets")).json()
    models = {m["id"]: m for g in groups for m in g["models"]}
    assert models[ids["normal"]]["scores"][0]["suite_id"] == SUITE
    assert models[ids["normal"]]["scores"][0]["tier"] == "full"
