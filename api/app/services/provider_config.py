from __future__ import annotations

from ..adapters.base import ProviderConfig
from ..core.crypto import decrypt
from ..models.orm import Provider


def to_config(provider: Provider) -> ProviderConfig:
    return ProviderConfig(
        id=provider.id,
        name=provider.name,
        base_url=provider.base_url,
        api_key=decrypt(provider.api_key_enc),
        protocol=provider.protocol,
        timeout_s=provider.timeout_s,
        concurrency=provider.concurrency,
        extra=dict(provider.extra_json or {}),
    )
