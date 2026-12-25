"""文本模型适配器的公共契约（docs/11 · 11.4）。

适配器只做协议转换：把统一的 ChatRequest 翻译成上游请求，把上游的流式响应
归一化为 ChatResult。不写数据库，不做判分。
"""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from ...adapters.ark import extract_error
from ...adapters.base import ProviderConfig, ProviderError

FinishReason = Literal["stop", "length", "tool_calls", "content_filter", "other"]


@dataclass
class Tool:
    name: str
    description: str
    # JSON Schema
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    name: str
    # 参数解析成 dict；不是合法 JSON 时为 None，原文保留在 raw_arguments
    arguments: dict[str, Any] | None
    raw_arguments: str
    id: str = ""


@dataclass
class Message:
    """统一消息格式。

    role:
      user / assistant：content 为文本；assistant 可带 tool_calls
      tool：工具结果，tool_call_id 指向对应的调用
    """

    role: Literal["user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str = ""


@dataclass
class ChatRequest:
    model: str
    messages: list[Message]
    system: str = ""
    tools: list[Tool] = field(default_factory=list)
    # auto / none / required / 指定工具名
    tool_choice: str = "auto"
    max_tokens: int = 1024
    temperature: float | None = None
    # 是否要求开启思考；None 表示不干预，用模型默认行为
    reasoning: bool | None = None
    # 思考强度（none / minimal / low / medium / high / xhigh / max）和思考预算；空为沿用上游默认
    reasoning_effort: str = ""
    reasoning_budget: int | None = None
    # 原样合并进请求体，用于各家的私有参数
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None


@dataclass
class ChatResult:
    content: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    finish_reason: FinishReason = "other"
    # 上游自报的模型名，原样保存
    model: str = ""
    ttft_ms: int | None = None
    latency_ms: int = 0
    # 拼接后的完整响应摘要，用于取证
    raw: dict[str, Any] = field(default_factory=dict)


def parse_arguments(raw: str) -> dict[str, Any] | None:
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def iter_sse(response: httpx.Response) -> AsyncIterator[tuple[str, str]]:
    """按 SSE 规范逐条产出 (event, data)；data 多行时用换行拼接。"""
    event = ""
    data: list[str] = []
    async for line in response.aiter_lines():
        if line == "":
            if data:
                yield event, "\n".join(data)
            event, data = "", []
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if name == "event":
            event = value
        elif name == "data":
            data.append(value)
    if data:
        yield event, "\n".join(data)


def _model_items(resp: httpx.Response) -> list[Any] | None:
    """解析 OpenAI 风格的模型列表 {"data": [...]}；不是这种结构时返回 None。"""
    try:
        data = resp.json()
    except ValueError:
        return None
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return data["data"]
    return None


class Stopwatch:
    """记录首个 token 到达时间与总耗时。"""

    def __init__(self) -> None:
        self.start = time.perf_counter()
        self.first: float | None = None

    def mark_first(self) -> None:
        if self.first is None:
            self.first = time.perf_counter()

    @property
    def ttft_ms(self) -> int | None:
        return None if self.first is None else int((self.first - self.start) * 1000)

    @property
    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self.start) * 1000)


class TextAdapter(ABC):
    protocol: str = ""
    default_path: str = ""

    def __init__(self, provider: ProviderConfig, http: httpx.AsyncClient) -> None:
        self.provider = provider
        self.http = http

    # ---- 配置 ----

    @property
    def extra(self) -> dict[str, Any]:
        return self.provider.extra or {}

    @property
    def stream(self) -> bool:
        # 个别中转不支持流式，可在平台设置里关闭；关闭后首字延迟记为空
        return self.extra.get("stream") is not False

    def path(self) -> str:
        path = str(self.extra.get("task_path") or self.default_path)
        return "/" + path.strip().strip("/")

    def url(self, path: str | None = None) -> str:
        base = self.provider.base_url.rstrip("/")
        path = path or self.path()
        # 很多中转文档给的地址带 /v1，和默认路径的 /v1 重复时只保留一个
        if base.endswith("/v1") and (path == "/v1" or path.startswith("/v1/")):
            path = path[len("/v1") :]
        return base + path

    def auth_headers(self, default_header: str, default_prefix: str) -> dict[str, str]:
        header = str(self.extra.get("auth_header") or default_header)
        prefix = self.extra.get("auth_prefix")
        prefix = default_prefix if prefix is None else str(prefix)
        value = f"{prefix} {self.provider.api_key}".strip() if prefix else self.provider.api_key
        return {header: value}

    @abstractmethod
    def headers(self) -> dict[str, str]: ...

    # ---- 调用 ----

    @abstractmethod
    def build_body(self, req: ChatRequest) -> dict[str, Any]: ...

    @abstractmethod
    def _read_json(self, data: dict[str, Any]) -> ChatResult: ...

    @abstractmethod
    async def _read_stream(self, response: httpx.Response, watch: Stopwatch) -> ChatResult: ...

    async def chat(self, req: ChatRequest) -> ChatResult:
        body = self.build_body(req)
        watch = Stopwatch()
        response = await self._post(body)
        try:
            if self.stream:
                result = await self._read_stream(response, watch)
            else:
                await response.aread()
                result = self._read_json(response.json())
        finally:
            await response.aclose()
        result.latency_ms = watch.elapsed_ms
        result.ttft_ms = watch.ttft_ms
        if (
            result.finish_reason == "other"
            and req.max_tokens
            and (result.usage.completion_tokens or 0) >= req.max_tokens
        ):
            # 有的中转输出到上限时不给结束原因（open-design 的 deepseek / glm 实测如此）：
            # 输出 token 数到了上限，就按截断算，免得「思考用完上限」和截断统计漏掉
            result.finish_reason = "length"
        return result

    def models_path(self) -> str:
        """模型列表接口：把对话路径最后一段换成 /models，例如 /v1/chat/completions → /v1/models。"""
        path = self.path()
        suffix = "/" + self.default_path.rsplit("/v1/", 1)[-1]
        if path.endswith(suffix):
            return path[: -len(suffix)] + "/models"
        return "/v1/models"

    async def probe(self, model: str | None = None) -> dict[str, Any]:
        """连通测试：先查模型列表（不花钱）；列表接口不可用且给了模型时，发一条极小的对话。"""
        resp = await self.http.get(self.url(self.models_path()), headers=self.headers(), timeout=15)
        models_url = self.url(self.models_path())
        items = _model_items(resp) if resp.status_code < 300 else None
        if items is not None:
            ids = [str(i.get("id")) for i in items if isinstance(i, dict) and i.get("id")]
            return {
                "ok": True,
                "message": f"鉴权通过，上游列出 {len(ids)} 个模型",
                "http_status": resp.status_code,
                "models": ids[:200],
            }
        if resp.status_code < 300:
            # 返回 200 但不是模型列表（常见是地址填错，打到了网关的网页控制台）
            code = "UNEXPECTED_RESPONSE"
            message = (
                f"{models_url} 返回的不是模型列表（{resp.headers.get('content-type', '未知类型')}），"
                "请检查接口地址和路径"
            )
        else:
            code, message, _ = extract_error(resp)
        if resp.status_code in (401, 403):
            raise ProviderError(code, message, http_status=resp.status_code)
        if model:
            result = await self.chat(
                ChatRequest(model=model, messages=[Message("user", "hi")], max_tokens=16)
            )
            return {
                "ok": True,
                "message": f"对话接口可用（{result.latency_ms} ms）",
                "http_status": 200,
                "models": [],
            }
        return {
            "ok": False,
            "message": message + "。在「模型」页添加一个模型后再测，会改用一条极小的对话来验证",
            "code": code,
            "http_status": resp.status_code,
        }

    async def _post(self, body: dict[str, Any]) -> httpx.Response:
        """发出请求；流式时返回尚未读取正文的响应，调用方负责关闭。"""
        request = self.http.build_request(
            "POST", self.url(), json=body, headers=self.headers(), timeout=self.timeout
        )
        response = await self.http.send(request, stream=True)
        if response.status_code >= 300:
            await response.aread()
            await response.aclose()
            code, message, retryable = extract_error(response)
            raise ProviderError(
                code, message, retryable=retryable, http_status=response.status_code
            )
        return response

    @property
    def timeout(self) -> float:
        return float(self.provider.timeout_s or 300)
