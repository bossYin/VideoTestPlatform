"""文本模型协议适配器。新增协议：实现 TextAdapter 并登记到 TEXT_ADAPTERS。"""

from __future__ import annotations

from typing import Any

from ...adapters.base import ProviderConfig
from .anthropic_messages import AnthropicMessagesAdapter
from .base import ChatRequest, ChatResult, Message, TextAdapter, Tool, ToolCall, Usage
from .openai_chat import OpenAIChatAdapter
from .openai_responses import OpenAIResponsesAdapter

TEXT_ADAPTERS: dict[str, type[TextAdapter]] = {
    OpenAIChatAdapter.protocol: OpenAIChatAdapter,
    OpenAIResponsesAdapter.protocol: OpenAIResponsesAdapter,
    AnthropicMessagesAdapter.protocol: AnthropicMessagesAdapter,
}


def build_text_adapter(provider: ProviderConfig, http: Any) -> TextAdapter:
    cls = TEXT_ADAPTERS.get(provider.protocol)
    if cls is None:
        raise ValueError(f"unknown text protocol: {provider.protocol}")
    return cls(provider, http)


__all__ = [
    "TEXT_ADAPTERS",
    "ChatRequest",
    "ChatResult",
    "Message",
    "TextAdapter",
    "Tool",
    "ToolCall",
    "Usage",
    "build_text_adapter",
]
