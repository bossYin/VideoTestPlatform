from __future__ import annotations

from typing import Any

from .base import ProviderAdapter, ProviderConfig
from .baidu import BaiduVodAdapter

ADAPTERS: dict[str, type[ProviderAdapter]] = {
    "baidu_vod": BaiduVodAdapter,
}


def build_adapter(provider: ProviderConfig, http: Any) -> ProviderAdapter:
    cls = ADAPTERS.get(provider.protocol)
    if cls is None:
        raise ValueError(f"unknown provider protocol: {provider.protocol}")
    return cls(provider, http)