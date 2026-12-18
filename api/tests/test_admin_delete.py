"""管理员删除：平台、模型连同全部记录，榜单和画廊里删掉某个通道。"""

from __future__ import annotations

from sqlalchemy import select

from app.models.orm import Batch, Provider, ProviderModel, TextJob, TextScore

from .conftest import login
from .fakes_text import FakeTextRelay, RelayRouter
from .test_text_batches import REF_HOST, TARGET_HOST, create, run_all, setup_channels
from .test_text_scores import SUITE, tools_responder, tools_suite  # noqa: F401
from .test_text_svg import CIRCLE, drawer


async def run_tools(admin_client, session, ids) -> str:
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id=SUITE, tier="full")
    assert resp.status_code == 201, resp.text
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=tools_responder(correct=True)),
            TARGET_HOST: FakeTextRelay(responder=tools_responder(correct=False)),
        }
    )
    await run_all(router, session)
    return resp.json()["batch_id"]


async def board(client) -> dict:
    resp = await client.get("/api/text/leaderboard", params={"suite_id": SUITE, "tier": "full"})
    return resp.json()


async def test_delete_model_purges_records(admin_client, session, tools_suite):  # noqa: F811
    ids = await setup_channels(admin_client)
    batch_id = await run_tools(admin_client, session, ids)

    resp = await admin_client.delete(f"/api/models/{ids['target']}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["text_jobs"] > 0 and resp.json()["scores"] == 1
    session.expire_all()
    assert await session.get(ProviderModel, ids["target"]) is None
    left = await session.scalars(select(TextJob).where(TextJob.provider_model_id == ids["target"]))
    assert left.all() == []
    # 批次里还有参照的记录，批次保留；报告里只剩参照
    assert await session.get(Batch, batch_id) is not None
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    assert [c["provider_model_id"] for c in report["channels"]] == [ids["ref"]]
    assert [r["provider_model_id"] for r in (await board(admin_client))["rows"]] == [ids["ref"]]


async def test_delete_provider_removes_empty_batches(admin_client, session, tools_suite):  # noqa: F811
    ids = await setup_channels(admin_client)
    batch_id = await run_tools(admin_client, session, ids)
    providers = {}
    for key in ("target", "ref"):
        model = await session.get(ProviderModel, ids[key])
        providers[key] = model.provider_id

    for key in ("target", "ref"):
        resp = await admin_client.delete(f"/api/providers/{providers[key]}")
        assert resp.status_code == 200, resp.text
    session.expire_all()
    assert await session.get(Provider, providers["target"]) is None
    assert (await session.scalars(select(ProviderModel))).all() == []
    # 两个通道都删了，批次空了也一起删
    assert await session.get(Batch, batch_id) is None


async def test_delete_refused_while_running(admin_client, session, tools_suite):  # noqa: F811
    ids = await setup_channels(admin_client)
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id=SUITE, tier="full")
    assert resp.status_code == 201
    resp = await admin_client.delete(f"/api/models/{ids['target']}")
    assert resp.status_code == 409
    assert "取消" in resp.json()["error"]["message"]


async def test_remove_channel_from_board(admin_client, session, tools_suite):  # noqa: F811
    ids = await setup_channels(admin_client)
    batch_id = await run_tools(admin_client, session, ids)
    version = (await board(admin_client))["version"]
    params = {"suite_id": SUITE, "version": version, "tier": "full"}

    resp = await admin_client.delete(
        "/api/text/leaderboard/scores", params={**params, "provider_model_id": ids["target"]}
    )
    assert resp.status_code == 200 and resp.json()["removed"] == 1
    assert [r["provider_model_id"] for r in (await board(admin_client))["rows"]] == [ids["ref"]]
    # 再打开旧报告，不会把删掉的成绩写回榜单；模型本身还在
    await admin_client.get(f"/api/text/batches/{batch_id}")
    rows = await session.scalars(
        select(TextScore).where(TextScore.provider_model_id == ids["target"])
    )
    assert rows.all() == []
    session.expire_all()
    assert await session.get(ProviderModel, ids["target"]) is not None
    resp = await admin_client.delete(
        "/api/text/leaderboard/scores", params={**params, "provider_model_id": ids["target"]}
    )
    assert resp.status_code == 404


async def test_remove_channel_from_gallery(admin_client, session):
    ids = await setup_channels(admin_client)
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="default", tier="draw")
    assert resp.status_code == 201, resp.text
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
            TARGET_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
        }
    )
    await run_all(router, session)

    resp = await admin_client.delete(
        "/api/text/leaderboard/drawings",
        params={"suite_id": "default", "provider_model_id": ids["target"]},
    )
    assert resp.status_code == 200 and resp.json()["removed"] == 3
    gallery = (
        await admin_client.get("/api/text/leaderboard/drawings", params={"suite_id": "default"})
    ).json()
    assert [c["provider_model_id"] for c in gallery["channels"]] == [ids["ref"]]


async def test_member_cannot_delete(admin_client, session):
    ids = await setup_channels(admin_client)
    await admin_client.post("/api/users", json={"username": "member2", "password": "member-pass-2"})
    await admin_client.post("/api/auth/logout")
    assert (await login(admin_client, "member2", "member-pass-2")).status_code == 200
    assert (await admin_client.delete(f"/api/models/{ids['target']}")).status_code == 403
    resp = await admin_client.delete(
        "/api/text/leaderboard/drawings",
        params={"suite_id": "default", "provider_model_id": ids["target"]},
    )
    assert resp.status_code == 403


async def test_delete_video_model_removes_files(admin_client, session):
    from app.models.orm import Asset, Job
    from app.services.storage import abs_path

    from .test_api import batch_payload, create_model, create_provider

    provider = await create_provider(admin_client)
    model = await create_model(admin_client, provider["id"])
    resp = await admin_client.post(
        "/api/batches", json=batch_payload(provider["id"], [model["id"]])
    )
    assert resp.status_code == 201, resp.text
    batch_id = resp.json()["batch_id"]
    jobs = (await session.scalars(select(Job).where(Job.batch_id == batch_id))).all()
    for item in jobs:
        item.status = "succeeded"
    job = jobs[0]
    rel = "videos/test/purge-me.mp4"
    path = abs_path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fake")
    session.add(Asset(id="as_purge", job_id=job.id, kind="video", rel_path=rel))
    await session.commit()

    resp = await admin_client.delete(f"/api/models/{model['id']}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["files"] == 1 and resp.json()["batches"] == 1
    assert not path.exists()
    session.expire_all()
    assert await session.get(Asset, "as_purge") is None
    assert await session.get(Batch, batch_id) is None


async def test_rename_canonical_moves_saved_scores(admin_client, session, tools_suite):  # noqa: F811
    ids = await setup_channels(admin_client)
    await run_tools(admin_client, session, ids)

    # 清空标准模型名：回落到上游模型名，旧成绩跟着改，榜单和画廊按同一个名分组
    resp = await admin_client.patch(f"/api/models/{ids['ref']}", json={"canonical_model": ""})
    assert resp.status_code == 200, resp.text
    model = await session.get(ProviderModel, ids["ref"])
    await session.refresh(model)
    rows = {r["provider_model_id"]: r for r in (await board(admin_client))["rows"]}
    assert rows[ids["ref"]]["canonical_model"] == model.upstream_model
    assert rows[ids["target"]]["canonical_model"] == "deepseek-v3"


async def test_init_db_syncs_saved_canonical(admin_client, session, tools_suite):  # noqa: F811
    from sqlalchemy import update

    from app.core.db import init_db

    ids = await setup_channels(admin_client)
    await run_tools(admin_client, session, ids)
    await session.execute(
        update(TextScore)
        .where(TextScore.provider_model_id == ids["ref"])
        .values(canonical_model="old-name")
    )
    await session.commit()
    await init_db()
    session.expire_all()
    rows = await session.scalars(
        select(TextScore.canonical_model).where(TextScore.provider_model_id == ids["ref"])
    )
    assert set(rows) == {"deepseek-v3"}
