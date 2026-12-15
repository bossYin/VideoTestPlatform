"""火山方舟（Ark）兼容协议适配器。

大多数 Seedance 中转沿用方舟 v3 的任务接口：
  POST {base}{task_path}
  GET  {base}{task_path}/{id}
不同中转只在 base_url、路径前缀和鉴权头上有差异，这些都放在平台配置里，
新增一家方舟兼容的中转不需要写代码。
"""
from __future__ import annotations

from typing import Any

import httpx

from .base import (
    PollResult,
    ProviderAdapter,
    ProviderError,
    SubmitRequest,
    SubmitResult,
)

DEFAULT_TASK_PATH = "/api/v3/contents/generations/tasks"

STATE_MAP = {
    "queued": "queued",
    "pending": "queued",
    "running": "running",
    "processing": "running",
    "succeeded": "succeeded",
    "success": "succeeded",
    "failed": "failed",
    "cancelled": "failed",
    "canceled": "failed",
    "expired": "failed",
}

# 上游业务码 → 内部错误码
CODE_MAP = {
    "SensitiveContentDetected": ("PROVIDER_MODERATION", False),
    "InputTextSensitiveContentDetected": ("PROVIDER_MODERATION", False),
    "InputImageSensitiveContentDetected": ("PROVIDER_MODERATION", False),
    "OutputVideoSensitiveContentDetected": ("PROVIDER_MODERATION", False),
    "QuotaExceeded": ("PROVIDER_QUOTA", False),
    "AccountOverdue": ("PROVIDER_QUOTA", False),
    "RateLimitExceeded": ("PROVIDER_RATE_LIMIT", True),
    "ResourceNotFound": ("PROVIDER_TASK_NOT_FOUND", False),
}


def extract_error(resp: httpx.Response) -> tuple[str, str, bool]:
    try:
        data: Any = resp.json()
    except Exception:
        data = {}
    err = data.get("error") if isinstance(data, dict) else None
    raw_code = ""
    message = ""
    if isinstance(err, dict):
        raw_code = str(err.get("code") or "")
        message = str(err.get("message") or "")
    elif isinstance(data, dict):
        raw_code = str(data.get("code") or "")
        message = str(data.get("message") or data.get("msg") or "")
    message = message or resp.text[:300]

    if raw_code in CODE_MAP:
        code, retryable = CODE_MAP[raw_code]
        return code, message, retryable
    if resp.status_code in (401, 403):
        return "PROVIDER_AUTH", message, False
    if resp.status_code == 402:
        return "PROVIDER_QUOTA", message or "余额不足", False
    if resp.status_code == 413:
        return "PROVIDER_PARAMETER", "请求体过大（参考素材太大），请压缩后重试", False
    if resp.status_code == 404:
        return "PROVIDER_TASK_NOT_FOUND", message, False
    if resp.status_code == 429:
        return "PROVIDER_RATE_LIMIT", message, True
    if resp.status_code >= 500:
        return "PROVIDER_ERROR", message, True
    if resp.status_code == 400:
        return "PROVIDER_PARAMETER", message, False
    return f"HTTP_{resp.status_code}", message, False


class ArkCompatibleAdapter(ProviderAdapter):
    protocol = "ark"
    fixed_task_path: str | None = None

    def task_path(self) -> str:
        if self.fixed_task_path:
            return self.fixed_task_path
        path = str((self.provider.extra or {}).get("task_path") or DEFAULT_TASK_PATH)
        return "/" + path.strip().strip("/")

    def _url(self, suffix: str = "") -> str:
        return self.provider.base_url.rstrip("/") + self.task_path() + suffix

    def _build_body(self, req: SubmitRequest) -> dict[str, Any]:
        content: list[dict[str, Any]] = [{"type": "text", "text": req.prompt}]
        for ref in req.references:
            if ref.kind == "image":
                content.append(
                    {"type": "image_url", "image_url": {"url": ref.url}, "role": ref.role}
                )
            else:
                content.append(
                    {"type": "video_url", "video_url": {"url": ref.url}, "role": ref.role}
                )
        body: dict[str, Any] = {
            "model": req.upstream_model,
            "content": content,
            "ratio": req.ratio,
            "duration": req.duration,
        }
        if req.watermark is not None:
            body["watermark"] = req.watermark
        if req.resolution:
            body["resolution"] = req.resolution
        if req.seed is not None:
            body["seed"] = req.seed
        if req.extra:
            body.update(req.extra)
        return body

    @staticmethod
    def _redact(body: dict[str, Any]) -> dict[str, Any]:
        """落库用：data URL 只保留前缀，避免把整张图塞进数据库。"""
        content = []
        for item in body.get("content", []):
            item = dict(item)
            for key in ("image_url", "video_url"):
                inner = item.get(key)
                if isinstance(inner, dict) and str(inner.get("url", "")).startswith("data:"):
                    url = str(inner["url"])
                    item[key] = {**inner, "url": url[:40] + f"...({len(url)} chars)"}
            content.append(item)
        return {**body, "content": content}

    async def submit(self, req: SubmitRequest) -> SubmitResult:
        body = self._build_body(req)
        self.last_request = self._redact(body)
        resp = await self.http.post(
            self._url(), json=body, headers=self.headers(), timeout=120
        )
        if resp.status_code >= 300:
            code, msg, retryable = extract_error(resp)
            raise ProviderError(
                code,
                msg,
                retryable=retryable,
                http_status=resp.status_code,
                raw=self.last_request,
            )
        data = resp.json()
        task_id = data.get("id") or data.get("task_id")
        if not task_id:
            raise ProviderError(
                "PROVIDER_BAD_RESPONSE",
                "响应缺少 id 字段",
                http_status=resp.status_code,
                raw=data,
            )
        return SubmitResult(task_id=str(task_id), raw=data)

    async def poll(self, task_id: str) -> PollResult:
        resp = await self.http.get(
            self._url("/" + task_id), headers=self.headers(), timeout=30
        )
        if resp.status_code >= 300:
            code, msg, retryable = extract_error(resp)
            raise ProviderError(
                code, msg, retryable=retryable, http_status=resp.status_code
            )
        data = resp.json()
        raw_state = str(data.get("status", "")).lower()
        state = STATE_MAP.get(raw_state, "unknown")
        content = data.get("content") or {}
        video_url = content.get("video_url") if isinstance(content, dict) else None
        usage = data.get("usage") or {}

        error_code = None
        error_message = None
        if state == "failed":
            error = data.get("error") or {}
            error_code = str(error.get("code") or "PROVIDER_FAILED")
            error_message = str(error.get("message") or "上游任务失败")

        return PollResult(
            state=state,
            video_url=video_url,
            error_code=error_code,
            error_message=error_message,
            usage=usage,
            raw=data,
        )

    async def probe(self) -> dict[str, Any]:
        """用一个不存在的任务 ID 探测鉴权，不产生费用。

        404 表示鉴权通过、路径正确。
        """
        fake_id = "vtp-probe-0000000000000000"
        resp = await self.http.get(
            self._url("/" + fake_id), headers=self.headers(), timeout=15
        )
        if resp.status_code == 404:
            return {"ok": True, "message": "鉴权通过，接口路径正确", "http_status": 404}
        code, msg, _ = extract_error(resp)
        if resp.status_code in (401, 403):
            raise ProviderError(
                "PROVIDER_AUTH", msg, http_status=resp.status_code, raw=resp.text[:300]
            )
        if resp.status_code < 300:
            return {"ok": True, "message": "接口可访问", "http_status": resp.status_code}
        return {"ok": False, "message": msg, "code": code, "http_status": resp.status_code}
