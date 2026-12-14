from __future__ import annotations

from typing import Any

from .ark import DEFAULT_TASK_PATH, ArkCompatibleAdapter
from .baidu import TASK_PATH as BAIDU_TASK_PATH
from .baidu import BaiduVodAdapter
from .base import ProviderAdapter, ProviderConfig

ADAPTERS: dict[str, type[ProviderAdapter]] = {
    "ark": ArkCompatibleAdapter,
    "baidu_vod": BaiduVodAdapter,
}

# 给设置页用的协议说明；supports_* 是默认能力，平台上可以单独覆盖。
PROTOCOLS: list[dict[str, Any]] = [
    {
        "key": "ark",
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
        "label": "百度智能云 VOD",
        "description": "百度智能云的 Seedance 通道，路径固定。",
        "default_base_url": "https://vod.gz.baidubce.com",
        "default_task_path": BAIDU_TASK_PATH,
        "task_path_editable": False,
        "supports_image_ref": False,
        "supports_video_ref": False,
        "notice": "百度智能云暂不支持参考图 / 参考视频，只能文生视频。",
    },
]

PROTOCOL_KEYS = [item["key"] for item in PROTOCOLS]


def protocol_info(key: str) -> dict[str, Any]:
    for item in PROTOCOLS:
        if item["key"] == key:
            return item
    return PROTOCOLS[0]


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


def build_adapter(provider: ProviderConfig, http: Any) -> ProviderAdapter:
    cls = ADAPTERS.get(provider.protocol)
    if cls is None:
        raise ValueError(f"unknown provider protocol: {provider.protocol}")
    return cls(provider, http)
