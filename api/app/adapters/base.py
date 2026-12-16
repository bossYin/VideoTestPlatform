"""适配器公共契约。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

JobState = Literal["queued", "running", "succeeded", "failed", "unknown"]


@dataclass
class ProviderConfig:
    id: int
    name: str
    base_url: str
    api_key: str
    protocol: str = "ark"
    timeout_s: int = 1000
    concurrency: int = 3
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Reference:
    """参考素材。url 已由调度层解析为上游可访问的地址（公网 URL 或 data URL）。"""

    kind: Literal["image", "video"]
    role: str
    url: str


@dataclass
class SubmitRequest:
    prompt: str
    upstream_model: str
    ratio: str = "16:9"
    duration: int = 5
    resolution: str | None = None
    seed: int | None = None
    watermark: bool | None = None
    references: list[Reference] = field(default_factory=list)
    # 模型输入方式：any（不限）/ text（文生）/ image（图生，首尾帧）/ reference（参考生）
    input_mode: str = "any"
    # 同一逻辑任务的幂等键；自动重试复用，手动重试换新
    idempotency_key: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class SubmitResult:
    task_id: str
    raw: dict[str, Any]


@dataclass
class PollResult:
    state: JobState
    video_url: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


class ProviderError(Exception):
    """上游错误，归一化后抛出。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        http_status: int | None = None,
        raw: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.http_status = http_status
        self.raw = raw


class ProviderAdapter(ABC):
    protocol: str = ""
    # 上传的参考视频怎么交给上游：public_url（需要 PUBLIC_BASE_URL）或 data_url（直接内嵌）
    video_ref_transport: str = "public_url"

    def __init__(self, provider: ProviderConfig, http: Any) -> None:
        self.provider = provider
        self.http = http
        self.last_request: dict[str, Any] | None = None

    @abstractmethod
    async def submit(self, req: SubmitRequest) -> SubmitResult:
        raise NotImplementedError

    @abstractmethod
    async def poll(self, task_id: str) -> PollResult:
        raise NotImplementedError

    async def probe(self) -> dict[str, Any]:
        """低成本连通性检查，默认不创建真实任务。"""
        return {"ok": True, "message": "not implemented"}

    def result_url(self, task_id: str, raw: dict[str, Any]) -> str | None:
        """成功后视频的下载地址。"""
        content = raw.get("content") or {}
        return content.get("video_url") if isinstance(content, dict) else None

    def download_headers(self) -> dict[str, str]:
        """下载视频时附加的请求头；默认不带鉴权（预签名链接）。"""
        return {}

    def headers(self) -> dict[str, str]:
        extra = self.provider.extra or {}
        header = str(extra.get("auth_header") or "Authorization")
        prefix = extra.get("auth_prefix")
        prefix = "Bearer" if prefix is None else str(prefix)
        value = f"{prefix} {self.provider.api_key}".strip() if prefix else self.provider.api_key
        return {
            header: value,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
