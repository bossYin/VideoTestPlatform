"""HTTP 接口测试：鉴权、权限、平台与模型管理、建批次校验。"""

from __future__ import annotations

import httpx
import pytest

from .conftest import ADMIN_PASSWORD, login
from .fakes import BASE_URL

SECRET_KEY = "sk-live-super-secret-9999"


async def create_provider(client: httpx.AsyncClient, **overrides) -> dict:
    payload = {"name": "中转 A", "protocol": "ark", "base_url": BASE_URL, "api_key": SECRET_KEY}
    payload.update(overrides)
    resp = await client.post("/api/providers", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def create_model(client: httpx.AsyncClient, provider_id: int, **overrides) -> dict:
    payload = {
        "alias": "seedance",
        "upstream_model": "seedance-fake",
        "price_per_run": 1.5,
        "durations": [5, 10],
        "resolutions": ["720p"],
    }
    payload.update(overrides)
    resp = await client.post(f"/api/providers/{provider_id}/models", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def batch_payload(provider_id: int, model_ids: list[int], **overrides) -> dict:
    payload = {
        "name": "冒烟测试",
        "targets": [{"provider_id": provider_id, "model_ids": model_ids}],
        "prompt": "一只猫在草地上奔跑",
        "ratio": "16:9",
        "duration": 5,
        "count": 2,
    }
    payload.update(overrides)
    return payload


# ---------------- 健康检查与鉴权 ----------------


async def test_health(client):
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


async def test_protected_endpoints_require_login(client):
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await client.get("/api/providers")).status_code == 401


async def test_login_success_sets_httponly_cookie(client):
    resp = await login(client, "admin", ADMIN_PASSWORD)
    assert resp.status_code == 200
    cookie = resp.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    me = await client.get("/api/auth/me")
    assert me.json()["user"]["username"] == "admin"
    assert me.json()["user"]["must_change_password"] is True


async def test_wrong_password_is_rejected_without_user_enumeration(client):
    wrong_pw = await login(client, "admin", "nope")
    no_user = await login(client, "ghost", "nope")
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


async def test_account_locks_after_five_failures(client):
    for _ in range(5):
        assert (await login(client, "admin", "nope")).status_code == 401
    # 锁定后即使密码正确也拒绝
    resp = await login(client, "admin", ADMIN_PASSWORD)
    assert resp.status_code == 423
    assert resp.json()["error"]["code"] == "ACCOUNT_LOCKED"


async def test_change_password_flow(admin_client):
    resp = await admin_client.post(
        "/api/auth/password",
        json={"old_password": ADMIN_PASSWORD, "new_password": "new-pass-456"},
    )
    assert resp.status_code == 200
    me = await admin_client.get("/api/auth/me")
    assert me.json()["user"]["must_change_password"] is False
    assert (await login(admin_client, "admin", ADMIN_PASSWORD)).status_code == 401
    assert (await login(admin_client, "admin", "new-pass-456")).status_code == 200


async def test_member_cannot_manage_providers(admin_client):
    resp = await admin_client.post(
        "/api/users", json={"username": "member1", "password": "member-pass-1"}
    )
    assert resp.status_code == 201
    await admin_client.post("/api/auth/logout")
    assert (await login(admin_client, "member1", "member-pass-1")).status_code == 200

    resp = await admin_client.post(
        "/api/providers",
        json={"name": "x", "base_url": BASE_URL, "api_key": SECRET_KEY},
    )
    assert resp.status_code == 403
    # 普通成员可以看平台列表
    assert (await admin_client.get("/api/providers")).status_code == 200


# ---------------- 平台与模型 ----------------


async def test_api_key_never_returned_in_plaintext(admin_client):
    created = await create_provider(admin_client)
    listed = await admin_client.get("/api/providers")
    for body in (created, *listed.json()):
        assert SECRET_KEY not in str(body)
        assert body["api_key_tail"] == SECRET_KEY[-4:]
        assert body["has_key"] is True


async def test_duplicate_provider_name_rejected(admin_client):
    await create_provider(admin_client)
    resp = await admin_client.post(
        "/api/providers",
        json={"name": "中转 A", "base_url": BASE_URL, "api_key": SECRET_KEY},
    )
    assert resp.status_code == 422


async def test_task_path_is_normalized(admin_client):
    provider = await create_provider(admin_client, task_path="custom/tasks/")
    assert provider["task_path"] == "/custom/tasks"


# ---------------- 建批次 ----------------


async def test_create_batch_expands_models_times_count(admin_client):
    provider = await create_provider(admin_client)
    m1 = await create_model(admin_client, provider["id"])
    m2 = await create_model(admin_client, provider["id"], alias="seedance-pro", price_per_run=3)

    resp = await admin_client.post(
        "/api/batches", json=batch_payload(provider["id"], [m1["id"], m2["id"], m1["id"]])
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    # 重复的模型去重：2 个模型 × 2 条
    assert data["job_count"] == 4
    assert data["estimated_cost"] == pytest.approx(2 * 1.5 + 2 * 3)

    detail = await admin_client.get(f"/api/batches/{data['batch_id']}")
    assert detail.status_code == 200


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"duration": 7}, "不支持时长"),
        ({"resolution": "1080p"}, "不支持分辨率"),
    ],
)
async def test_create_batch_validates_model_capabilities(admin_client, overrides, message):
    provider = await create_provider(admin_client)
    model = await create_model(admin_client, provider["id"])
    resp = await admin_client.post(
        "/api/batches", json=batch_payload(provider["id"], [model["id"]], **overrides)
    )
    assert resp.status_code == 422
    assert message in resp.json()["error"]["message"]


async def test_create_batch_rejects_disabled_provider(admin_client):
    provider = await create_provider(admin_client)
    model = await create_model(admin_client, provider["id"])
    await admin_client.patch(f"/api/providers/{provider['id']}", json={"enabled": False})
    resp = await admin_client.post(
        "/api/batches", json=batch_payload(provider["id"], [model["id"]])
    )
    assert resp.status_code == 422
    assert "已停用" in resp.json()["error"]["message"]


async def test_create_batch_rejects_model_of_other_provider(admin_client):
    a = await create_provider(admin_client)
    b = await create_provider(admin_client, name="中转 B")
    model_b = await create_model(admin_client, b["id"])
    resp = await admin_client.post("/api/batches", json=batch_payload(a["id"], [model_b["id"]]))
    assert resp.status_code == 422
    assert "不属于" in resp.json()["error"]["message"]


async def test_text_only_model_rejects_references(admin_client):
    provider = await create_provider(admin_client)
    model = await create_model(admin_client, provider["id"], input_mode="text")
    payload = batch_payload(
        provider["id"],
        [model["id"]],
        references=[{"url": "https://img.test/a.png", "kind": "image", "role": "reference_image"}],
    )
    resp = await admin_client.post("/api/batches", json=payload)
    assert resp.status_code == 422
    assert "文生视频" in resp.json()["error"]["message"]
