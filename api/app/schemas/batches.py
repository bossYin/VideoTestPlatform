from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TargetIn(BaseModel):
    provider_id: int
    model_ids: list[int] = Field(min_length=1, max_length=20)


class RefIn(BaseModel):
    ref_id: str | None = Field(default=None, max_length=32)
    url: str | None = Field(default=None, max_length=2000)
    kind: str | None = Field(default=None, max_length=8)
    role: str | None = Field(default=None, max_length=32)


class BatchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    targets: list[TargetIn] = Field(min_length=1, max_length=20)
    # 直接写一条提示词，或者从提示词库挑几条（素材跟着提示词走），二选一
    prompt: str = Field(default="", max_length=2000)
    prompt_ids: list[int] = Field(default_factory=list, max_length=50)
    ratio: str = Field(min_length=1, max_length=16)
    duration: int = Field(ge=1, le=30)
    resolution: str | None = Field(default=None, max_length=16)
    count: int = Field(default=1, ge=1, le=5)
    seed: int | None = Field(default=None, ge=0)
    references: list[RefIn] = Field(default_factory=list, max_length=12)
    options: dict[str, Any] = Field(default_factory=dict)
