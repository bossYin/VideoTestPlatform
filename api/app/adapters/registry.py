from __future__ import annotations

from typing import Any

from .ark import DEFAULT_TASK_PATH, ArkCompatibleAdapter
from .baidu import TASK_PATH as BAIDU_TASK_PATH
from .baidu import BaiduVodAdapter
from .base import ProviderAdapter, ProviderConfig
from .openai_video import DEFAULT_TASK_PATH as OPENAI_VIDEO_PATH
from .openai_video import OpenAIVideoAdapter

TEXT_PROTOCOL_KEYS = ("openai_chat", "openai_responses", "anthropic_messages")

ADAPTERS: dict[str, type[ProviderAdapter]] = {
    "ark": ArkCompatibleAdapter,
    "baidu_vod": BaiduVodAdapter,
    "openai_video": OpenAIVideoAdapter,
}

# 给设置页用的协议说明；supports_* 是默认能力，平台上可以单独覆盖。
# modality 决定平台属于视频生成还是代码生成，一个平台只属于一种。
PROTOCOLS: list[dict[str, Any]] = [
    {
        "key": "ark",
        "modality": "video",
        "label": "方舟兼容（通用）",
        "description": "接口格式与火山方舟 v3 视频生成一致的中转都选这个，只需填地址、路径和密钥。",
        "default_base_url": "https://ark.cn-beijing.volces.com",
        "default_task_path": DEFAULT_TASK_PATH,
        "task_path_editable": True,
        "supports_image_ref": True,
        "supports_video_ref": True,
        "notice": "",
    },
    {
        "key": "baidu_vod",
        "modality": "video",
        "label": "百度智能云 VOD",
        "description": "百度智能云的 Seedance 通道，路径固定。",
        "default_base_url": "https://vod.gz.baidubce.com",
        "default_task_path": BAIDU_TASK_PATH,
        "task_path_editable": False,
        "supports_image_ref": False,
        "supports_video_ref": False,
        "notice": "",
    },
    {
        "key": "openai_video",
        "modality": "video",
        "label": "OpenAI 视频格式（/v1/videos）",
        "description": "TeamoRouter 等用 POST /v1/videos 创建、GET /v1/videos/{id} 查询的中转选这个。参考素材直接内嵌，不需要公网地址。",
        "default_base_url": "https://api.teamorouter.ai",
        "default_task_path": OPENAI_VIDEO_PATH,
        "task_path_editable": True,
        "supports_image_ref": True,
        "supports_video_ref": True,
        "notice": "",
    },
    {
        "key": "openai_chat",
        "modality": "text",
        "label": "OpenAI Chat 格式（/v1/chat/completions）",
        "description": "DeepSeek、GLM、GPT 及绝大多数中转都提供这个格式。地址填到域名或 /v1 之前。",
        "default_base_url": "https://api.deepseek.com",
        "default_task_path": "/v1/chat/completions",
        "task_path_editable": True,
        "default_auth_header": "Authorization",
        "default_auth_prefix": "Bearer",
        "supports_image_ref": False,
        "supports_video_ref": False,
        "notice": "",
    },
    {
        "key": "openai_responses",
        "modality": "text",
        "label": "OpenAI Responses 格式（/v1/responses）",
        "description": "OpenAI 新版接口格式，公司自有中转 MR 等网关使用。地址填到域名或 /v1 之前。",
        "default_base_url": "https://api.openai.com",
        "default_task_path": "/v1/responses",
        "task_path_editable": True,
        "default_auth_header": "Authorization",
        "default_auth_prefix": "Bearer",
        "supports_image_ref": False,
        "supports_video_ref": False,
        "notice": "",
    },
    {
        "key": "anthropic_messages",
        "modality": "text",
        "label": "Anthropic Messages 格式（/v1/messages）",
        "description": "Claude 官方及兼容中转；部分国内厂商也提供这个格式的入口。",
        "default_base_url": "https://api.anthropic.com",
        "default_task_path": "/v1/messages",
        "task_path_editable": True,
        "default_auth_header": "x-api-key",
        "default_auth_prefix": "",
        "supports_image_ref": False,
        "supports_video_ref": False,
        "notice": "",
    },
]

for _item in PROTOCOLS:
    _item.setdefault("default_auth_header", "Authorization")
    _item.setdefault("default_auth_prefix", "Bearer")

PROTOCOL_KEYS = [item["key"] for item in PROTOCOLS]


def protocol_info(key: str) -> dict[str, Any]:
    for item in PROTOCOLS:
        if item["key"] == key:
            return item
    return PROTOCOLS[0]


def modality_of(protocol: str) -> str:
    return "text" if protocol in TEXT_PROTOCOL_KEYS else "video"


def capabilities(protocol: str, extra: dict[str, Any] | None) -> dict[str, Any]:
    """平台的有效能力：平台配置优先，未配置时取协议默认值。"""
    info = protocol_info(protocol)
    extra = extra or {}

    def pick(key: str) -> Any:
        value = extra.get(key)
        return info[key] if value is None else value

    return {
        "supports_image_ref": bool(pick("supports_image_ref")),
        "supports_video_ref": bool(pick("supports_video_ref")),
        "notice": str(extra.get("notice") or info["notice"] or ""),
    }


def adapter_class(protocol: str) -> type[ProviderAdapter]:
    return ADAPTERS.get(protocol, ArkCompatibleAdapter)


def build_adapter(provider: ProviderConfig, http: Any) -> ProviderAdapter:
    cls = ADAPTERS.get(provider.protocol)
    if cls is None:
        raise ValueError(f"unknown provider protocol: {provider.protocol}")
    return cls(provider, http)
