"""模拟中转站：在内存里扮演方舟兼容协议 / OpenAI 视频协议的上游。

通过 httpx.MockTransport 挂到 AsyncClient 上，适配器和调度器拿到的就是一个
普通的 httpx 客户端，不发真实网络请求、不花钱、结果可复现。

用法：
    relay = FakeRelay(video_bytes=...)
    async with relay.client() as http:
        adapter = build_adapter(config, http)
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

BASE_URL = "https://relay.test"
ARK_PATH = "/api/v3/contents/generations/tasks"
OPENAI_PATH = "/v1/videos"
VIDEO_URL = f"{BASE_URL}/files/output.mp4"
API_KEY = "test-key-0000000000"


@dataclass
class FakeTask:
    id: str
    body: dict[str, Any]
    # 每次查询依次返回的状态，用完后停在最后一个
    states: list[str]
    polls: int = 0
    error: dict[str, Any] | None = None


@dataclass
class FakeRelay:
    video_bytes: bytes = b""
    # 任务查询时依次返回的状态
    states: list[str] = field(default_factory=lambda: ["queued", "running", "succeeded"])
    # 提交时依次返回的 HTTP 错误码；为空表示正常受理
    submit_errors: list[int] = field(default_factory=list)
    fail_error: dict[str, Any] | None = None
    api_key: str = API_KEY

    tasks: dict[str, FakeTask] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)
    _ids: Any = field(default_factory=lambda: itertools.count(1))

    # ---- 外部入口 ----

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    def submitted_bodies(self) -> list[dict[str, Any]]:
        return [task.body for task in self.tasks.values()]

    # ---- 路由 ----

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path

        if path == "/files/output.mp4":
            return httpx.Response(200, content=self.video_bytes)

        if request.headers.get("Authorization") != f"Bearer {self.api_key}":
            return _json(401, {"error": {"code": "AuthenticationError", "message": "bad key"}})

        routes: list[tuple[str, str, Callable[[httpx.Request, str], httpx.Response]]] = [
            ("POST", ARK_PATH, self._ark_submit),
            ("GET", ARK_PATH + "/", self._ark_poll),
            ("POST", OPENAI_PATH, self._openai_submit),
            ("GET", OPENAI_PATH + "/", self._openai_get),
            ("GET", "/v1/models", self._models),
        ]
        for method, prefix, fn in routes:
            if request.method != method:
                continue
            if prefix.endswith("/") and path.startswith(prefix):
                return fn(request, path[len(prefix) :])
            if path == prefix:
                return fn(request, "")
        return _json(404, {"error": {"code": "NotFound", "message": path}})

    # ---- 公共逻辑 ----

    def _create(self, request: httpx.Request) -> FakeTask | httpx.Response:
        if self.submit_errors:
            status = self.submit_errors.pop(0)
            return _json(status, {"error": {"code": f"E{status}", "message": f"upstream {status}"}})
        task = FakeTask(
            id=f"task-{next(self._ids)}",
            body=json.loads(request.content or b"{}"),
            states=list(self.states),
            error=self.fail_error,
        )
        self.tasks[task.id] = task
        return task

    def _advance(self, task_id: str) -> FakeTask | None:
        task = self.tasks.get(task_id)
        if task is None:
            return None
        task.polls += 1
        return task

    @staticmethod
    def _state(task: FakeTask) -> str:
        return task.states[min(task.polls - 1, len(task.states) - 1)]

    # ---- 方舟兼容协议 ----

    def _ark_submit(self, request: httpx.Request, _rest: str) -> httpx.Response:
        task = self._create(request)
        if isinstance(task, httpx.Response):
            return task
        return _json(200, {"id": task.id})

    def _ark_poll(self, _request: httpx.Request, task_id: str) -> httpx.Response:
        task = self._advance(task_id)
        if task is None:
            return _json(404, {"error": {"code": "ResourceNotFound", "message": "no task"}})
        state = self._state(task)
        data: dict[str, Any] = {"id": task.id, "model": task.body.get("model"), "status": state}
        if state == "succeeded":
            data["content"] = {"video_url": VIDEO_URL}
            data["usage"] = {"completion_tokens": 108900, "total_tokens": 108900}
        if state == "failed":
            data["error"] = task.error or {"code": "InternalError", "message": "boom"}
        return _json(200, data)

    # ---- OpenAI 视频协议 ----

    def _openai_submit(self, request: httpx.Request, _rest: str) -> httpx.Response:
        task = self._create(request)
        if isinstance(task, httpx.Response):
            return task
        return _json(200, {"id": task.id, "object": "video", "status": "queued"})

    def _openai_get(self, request: httpx.Request, rest: str) -> httpx.Response:
        if rest.endswith("/content"):
            task_id = rest[: -len("/content")]
            if task_id not in self.tasks:
                return _json(404, {"error": {"message": "no task"}})
            return httpx.Response(200, content=self.video_bytes)
        task = self._advance(rest)
        if task is None:
            return _json(404, {"error": {"message": "no task"}})
        mapping = {"running": "in_progress", "succeeded": "completed"}
        state = self._state(task)
        data: dict[str, Any] = {"id": task.id, "status": mapping.get(state, state)}
        if state == "failed":
            data["error"] = task.error or {"code": "generation_failed", "message": "boom"}
        return _json(200, data)

    def _models(self, _request: httpx.Request, _rest: str) -> httpx.Response:
        return _json(200, {"data": [{"id": "seedance-fake"}, {"id": "sora-fake"}]})


def _json(status: int, data: dict[str, Any]) -> httpx.Response:
    return httpx.Response(status, json=data)
