"""提示词库：带素材和默认规格、从生成结果存入、一次挑几条发起。"""

from __future__ import annotations

from .test_api import batch_payload, create_model, create_provider

IMAGE = {"url": "https://img.example.com/cat.png", "kind": "image", "role": "first_frame"}


async def save(client, title, body, **extra) -> dict:
    resp = await client.post("/api/prompts", json={"title": title, "body": body, **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_prompt_keeps_refs_and_specs(admin_client):
    made = await save(
        admin_client,
        "猫",
        "猫在跑",
        references=[IMAGE],
        ratio="9:16",
        duration=5,
        resolution="720p",
    )
    assert made["refs"][0]["role"] == "first_frame" and made["refs"][0]["name"] == "cat.png"
    assert (made["ratio"], made["duration"], made["resolution"]) == ("9:16", 5, "720p")
    url = f"/api/prompts/{made['id']}"
    # 只改标题不动素材；素材和规格都能清空
    kept = (await admin_client.patch(url, json={"title": "小猫"})).json()
    assert kept["title"] == "小猫" and len(kept["refs"]) == 1
    cleared = (await admin_client.patch(url, json={"references": [], "duration": None})).json()
    assert cleared["refs"] == [] and cleared["duration"] is None and cleared["ratio"] == "9:16"
    bad = {"title": "x", "body": "y", "references": [IMAGE, IMAGE]}
    assert (await admin_client.post("/api/prompts", json=bad)).status_code == 422


async def test_batch_from_picked_prompts(admin_client):
    provider = await create_provider(admin_client)
    model = await create_model(admin_client, provider["id"])
    cat = await save(admin_client, "猫", "猫在跑", references=[IMAGE])
    dog = await save(admin_client, "狗", "狗在跳")

    def body(**extra):
        payload = batch_payload(provider["id"], [model["id"]], prompt="", **extra)
        return payload

    async def fails(text, **extra):
        resp = await admin_client.post("/api/batches", json=body(**extra))
        assert resp.status_code == 422 and text in resp.json()["error"]["message"], resp.text

    await fails("填写提示词")
    await fails("不能再另写", prompt_ids=[dog["id"]], references=[IMAGE])
    await fails("已经被删除", prompt_ids=[dog["id"], 999])

    ids = [cat["id"], dog["id"], cat["id"]]
    resp = await admin_client.post("/api/batches", json=body(prompt_ids=ids))
    assert resp.status_code == 201, resp.text
    assert resp.json()["job_count"] == 4
    detail = (await admin_client.get(f"/api/batches/{resp.json()['batch_id']}")).json()
    assert [q["title"] for q in detail["questions"]] == ["猫", "狗"]
    assert detail["prompt"] == "" and detail["refs"] == []
    jobs = [(j["question"], len(j["refs"])) for j in detail["jobs"]]
    assert jobs == [("猫", 1), ("猫", 1), ("狗", 0), ("狗", 0)]

    # 只支持文生的模型：说明是哪一条提示词不行
    await admin_client.patch(f"/api/models/{model['id']}", json={"input_mode": "text"})
    await fails("「猫」", prompt_ids=ids)

    # 从结果存回提示词库，素材和规格一起带上
    job_id = detail["jobs"][0]["id"]
    made = await admin_client.post(
        "/api/prompts/from-job", json={"job_id": job_id, "title": "跑猫"}
    )
    assert made.status_code == 201, made.text
    assert made.json()["body"] == "猫在跑" and len(made.json()["refs"]) == 1
    assert (made.json()["ratio"], made.json()["duration"]) == ("16:9", 5)
    none = await admin_client.post("/api/prompts/from-job", json={"job_id": "no", "title": "x"})
    assert none.status_code == 404


async def test_handwritten_batch_unchanged(admin_client):
    provider = await create_provider(admin_client)
    model = await create_model(admin_client, provider["id"])
    payload = batch_payload(provider["id"], [model["id"]], references=[IMAGE])
    batch = (await admin_client.post("/api/batches", json=payload)).json()
    detail = (await admin_client.get(f"/api/batches/{batch['batch_id']}")).json()
    assert detail["questions"] == [] and detail["prompt"] == payload["prompt"]
    assert len(detail["refs"]) == 1 and detail["jobs"][0]["question"] is None
