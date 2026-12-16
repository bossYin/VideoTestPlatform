"""OpenAI 视频格式适配器（POST /v1/videos），用于 TeamoRouter 等中转。

接口（据 TeamoRouter 接入指南，2026-12-14 核验）：
  POST {base}{path}                创建任务，返回 id
  GET  {base}{path}/{id}           查询，status = queued / in_progress / completed / failed
  GET  {base}{path}/{id}/content   下载成片（需鉴权，可能 302 到存储，跨域跳转不带鉴权头）
  GET  {base}/v1/models?type=video 模型目录，用来做免费的连通测试
创建请求带 Idempotency-Key，同一逻辑任务重试复用，避免重复扣费。

字段按模型输入方式区分：
  文生 / 图生：标准字段 seconds（字符串）+ size（宽x高），图生首帧用 input_reference
  参考生：duration（"7s"）+ resolution + aspect_ratio + reference_image_urls / reference_video_urls
参考素材均可用 data URL 内嵌，因此上传的参考视频不需要公网地址。
"""

from __future__ import annotations

from typing import Any

from .ark import extract_error
from .base import (
    PollResult,
    ProviderAdapter,
    ProviderError,
    SubmitRequest,
    SubmitResult,
)

DEFAULT_TASK_PATH = "/v1/videos"

STATE_MAP = {
    "queued": "queued",
    "pending": "queued",
    "in_progress": "running",
    "processing": "running",
    "running": "running",
    "completed": "succeeded",
    "succeeded": "succeeded",
    "failed": "failed",
    "canceled": "failed",
    "cancelled": "failed",
    "expired": "failed",
}

SHORT_SIDE = {"480p": 480, "720p": 720, "1080p": 1080}


def size_for(ratio: str, resolution: str | None) -> str | None:
    """按比例和清晰度档位算像素尺寸（宽在前），短边等于档位。"""
    short = SHORT_SIDE.get(resolution or "")
    if short is None or ":" not in ratio:
        return None
    try:
        a, b = (float(x) for x in ratio.split(":", 1))
    except ValueError:
        return None
    if a <= 0 or b <= 0:
        return None
    long = int(round(short * max(a, b) / min(a, b) / 2) * 2)
    return f"{long}x{short}" if a >= b else f"{short}x{long}"


def _redact_url(url: str) -> str:
    return url[:40] + f"...({len(url)} chars)" if url.startswith("data:") else url


class OpenAIVideoAdapter(ProviderAdapter):
    protocol = "openai_video"
    video_ref_transport = "data_url"

    def task_path(self) -> str:
        path = str((self.provider.extra or {}).get("task_path") or DEFAULT_TASK_PATH)
        return "/" + path.strip().strip("/")

    def _url(self, suffix: str = "") -> str:
        return self.provider.base_url.rstrip("/") + self.task_path() + suffix

    def _mode(self, req: SubmitRequest) -> str:
        if req.input_mode in ("text", "image", "reference"):
            return req.input_mode
        roles = {ref.role for ref in req.references}
        if not req.references:
            return "text"
        if roles <= {"first_frame", "last_frame"}:
            return "image"
        return "reference"

    def _build_body(self, req: SubmitRequest) -> dict[str, Any]:
        mode = self._mode(req)
        body: dict[str, Any] = {"model": req.upstream_model, "prompt": req.prompt}

        if mode == "reference":
            body["duration"] = f"{req.duration}s"
            body["aspect_ratio"] = req.ratio
            if req.resolution:
                body["resolution"] = req.resolution
            images = [r.url for r in req.references if r.kind == "image"]
            videos = [r.url for r in req.references if r.kind == "video"]
            if images:
                body["reference_image_urls"] = images
            if videos:
                body["reference_video_urls"] = videos
        else:
            body["seconds"] = str(req.duration)
            size = size_for(req.ratio, req.resolution)
            if size:
                body["size"] = size
            if mode == "image":
                if any(r.role == "last_frame" for r in req.references):
                    raise ProviderError(
                        "PROVIDER_PARAMETER", "该平台的尾帧字段尚未确认，请只用首帧"
                    )
                first = next((r for r in req.references if r.kind == "image"), None)
                if first is None:
                    raise ProviderError("PROVIDER_PARAMETER", "图生视频模型需要一张首帧图")
                body["input_reference"] = {"image_url": first.url}

        if req.extra:
            body.update(req.extra)
        return body

    @staticmethod
    def _redact(body: dict[str, Any]) -> dict[str, Any]:
        out = dict(body)
        for key in ("reference_image_urls", "reference_video_urls"):
            if key in out:
                out[key] = [_redact_url(str(u)) for u in out[key]]
        if isinstance(out.get("input_reference"), dict):
            ref = dict(out["input_reference"])
            if "image_url" in ref:
                ref["image_url"] = _redact_url(str(ref["image_url"]))
            out["input_reference"] = ref
        return out

    async def submit(self, req: SubmitRequest) -> SubmitResult:
        body = self._build_body(req)
        self.last_request = self._redact(body)
        headers = self.headers()
        if req.idempotency_key:
            headers["Idempotency-Key"] = req.idempotency_key
        resp = await self.http.post(self._url(), json=body, headers=headers, timeout=180)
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
        task_id = data.get("id")
        if not task_id:
            raise ProviderError(
                "PROVIDER_BAD_RESPONSE",
                "创建响应缺少 id，请到平台控制台核对是否已受理",
                http_status=resp.status_code,
                raw=data,
            )
        return SubmitResult(task_id=str(task_id), raw=data)

    async def poll(self, task_id: str) -> PollResult:
        resp = await self.http.get(self._url("/" + task_id), headers=self.headers(), timeout=30)
        if resp.status_code >= 300:
            code, msg, retryable = extract_error(resp)
            raise ProviderError(code, msg, retryable=retryable, http_status=resp.status_code)
        data = resp.json()
        state = STATE_MAP.get(str(data.get("status", "")).lower(), "unknown")

        error_code = None
        error_message = None
        if state == "failed":
            error = data.get("error")
            if isinstance(error, dict):
                error_code = str(error.get("code") or "PROVIDER_FAILED")
                error_message = str(error.get("message") or "上游任务失败")
            else:
                error_code = "PROVIDER_FAILED"
                error_message = str(error or data.get("error_details") or "上游任务失败")
            if str(data.get("status", "")).lower() == "expired":
                error_code = "PROVIDER_EXPIRED"

        return PollResult(
            state=state,
            video_url=self._url("/" + task_id + "/content") if state == "succeeded" else None,
            error_code=error_code,
            error_message=error_message,
            usage=data.get("usage") or {},
            raw=data,
        )

    def result_url(self, task_id: str, raw: dict[str, Any]) -> str | None:
        return self._url("/" + task_id + "/content") if task_id else None

    def download_headers(self) -> dict[str, str]:
        headers = self.headers()
        headers.pop("Content-Type", None)
        headers["Accept"] = "*/*"
        return headers

    async def probe(self) -> dict[str, Any]:
        """查模型目录，不产生费用。"""
        prefix = self.task_path().rsplit("/", 1)[0]
        url = self.provider.base_url.rstrip("/") + prefix + "/models?type=video"
        resp = await self.http.get(url, headers=self.headers(), timeout=20)
        if resp.status_code in (401, 403):
            _, msg, _ = extract_error(resp)
            raise ProviderError("PROVIDER_AUTH", msg, http_status=resp.status_code)
        if resp.status_code >= 300:
            code, msg, _ = extract_error(resp)
            return {"ok": False, "message": msg, "code": code, "http_status": resp.status_code}
        try:
            models = [m.get("id") for m in resp.json().get("data", []) if isinstance(m, dict)]
        except Exception:  # noqa: BLE001
            models = []
        return {
            "ok": True,
            "message": f"鉴权通过，账号可见 {len(models)} 个视频模型",
            "models": models,
            "http_status": resp.status_code,
        }
