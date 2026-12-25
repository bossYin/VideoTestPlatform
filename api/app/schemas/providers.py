from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

# 模型输入方式：any 不限 / text 文生 / image 图生（首尾帧）/ reference 参考生
InputMode = Literal["any", "text", "image", "reference"]
# 参照等级：A 官方直连 / B 可信云厂商（C、D 由系统自动产生，不在模型上配置）
ReferenceTier = Literal["A", "B"]
# 思考强度，从不思考到最强
ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]
Protocol = Literal[
    "ark", "baidu_vod", "openai_video", "openai_chat", "openai_responses", "anthropic_messages"
]


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    protocol: Protocol = "ark"
    base_url: str = Field(min_length=8, max_length=255)
    api_key: str = Field(min_length=8, max_length=4096)
    concurrency: int = Field(default=3, ge=1, le=20)
    timeout_s: int = Field(default=1000, ge=60, le=3600)
    enabled: bool = True
    # 方舟兼容协议可改接口路径；鉴权头默认 Authorization: Bearer <key>
    task_path: str | None = Field(default=None, max_length=255)
    auth_header: str | None = Field(default=None, max_length=64)
    auth_prefix: str | None = Field(default=None, max_length=32)
    # 能力覆盖；为空时取协议默认值
    supports_image_ref: bool | None = None
    supports_video_ref: bool | None = None
    notice: str | None = Field(default=None, max_length=200)
    # 文本协议：是否流式（关闭后测不到首字延迟）；开关思考时合并进请求体的片段
    stream: bool | None = None
    reasoning_on: dict[str, Any] | None = None
    reasoning_off: dict[str, Any] | None = None


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    protocol: Protocol | None = None
    base_url: str | None = Field(default=None, min_length=8, max_length=255)
    api_key: str | None = Field(default=None, min_length=8, max_length=4096)
    concurrency: int | None = Field(default=None, ge=1, le=20)
    timeout_s: int | None = Field(default=None, ge=60, le=3600)
    enabled: bool | None = None
    task_path: str | None = Field(default=None, max_length=255)
    auth_header: str | None = Field(default=None, max_length=64)
    auth_prefix: str | None = Field(default=None, max_length=32)
    supports_image_ref: bool | None = None
    supports_video_ref: bool | None = None
    notice: str | None = Field(default=None, max_length=200)
    stream: bool | None = None
    reasoning_on: dict[str, Any] | None = None
    reasoning_off: dict[str, Any] | None = None


EXTRA_FIELDS = (
    "task_path",
    "auth_header",
    "auth_prefix",
    "supports_image_ref",
    "supports_video_ref",
    "notice",
    "stream",
    "reasoning_on",
    "reasoning_off",
)


class ModelCreate(BaseModel):
    alias: str = Field(min_length=1, max_length=64)
    upstream_model: str = Field(min_length=1, max_length=128)
    canonical_model: str | None = Field(default=None, max_length=64)
    price_per_run: float = Field(default=0, ge=0)
    price_unit: Literal["run", "second", "token"] = "run"
    ratios: list[str] = Field(default_factory=lambda: ["16:9", "9:16", "1:1"])
    durations: list[int] = Field(default_factory=lambda: [5, 10])
    resolutions: list[str] = Field(default_factory=lambda: ["720p"])
    param_style: Literal["body", "prompt_suffix"] = "body"
    input_mode: InputMode = "any"
    enabled: bool = True
    # 以下为文本模型字段（docs/11 · 11.7），视频模型忽略
    is_reference: bool = False
    reference_tier: ReferenceTier | None = None
    context_window: int | None = Field(default=None, ge=1024, le=10_000_000)
    supports_tools: bool = True
    supports_reasoning: bool = False
    reasoning_effort: ReasoningEffort | None = None
    reasoning_budget: int | None = Field(default=None, ge=1024, le=131072)
    # 每百万 token 单价（元）
    price_input: float = Field(default=0, ge=0)
    price_output: float = Field(default=0, ge=0)


class ModelUpdate(BaseModel):
    alias: str | None = Field(default=None, min_length=1, max_length=64)
    upstream_model: str | None = Field(default=None, min_length=1, max_length=128)
    canonical_model: str | None = Field(default=None, max_length=64)
    price_per_run: float | None = Field(default=None, ge=0)
    price_unit: Literal["run", "second", "token"] | None = None
    ratios: list[str] | None = None
    durations: list[int] | None = None
    resolutions: list[str] | None = None
    param_style: Literal["body", "prompt_suffix"] | None = None
    input_mode: InputMode | None = None
    enabled: bool | None = None
    is_reference: bool | None = None
    reference_tier: ReferenceTier | None = None
    context_window: int | None = Field(default=None, ge=1024, le=10_000_000)
    supports_tools: bool | None = None
    supports_reasoning: bool | None = None
    reasoning_effort: ReasoningEffort | None = None
    reasoning_budget: int | None = Field(default=None, ge=1024, le=131072)
    price_input: float | None = Field(default=None, ge=0)
    price_output: float | None = Field(default=None, ge=0)
