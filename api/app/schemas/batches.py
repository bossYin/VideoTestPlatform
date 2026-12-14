from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TargetIn(BaseModel):
    provider_id: int
    model_ids: list[int] = Field(min_length=1, max_length=20)


class BatchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    targets: list[TargetIn] = Field(min_length=1, max_length=20)
    prompt: str = Field(min_length=1, max_length=2000)
    ratio: str = Field(min_length=1, max_length=16)
    duration: int = Field(ge=1, le=30)
    resolution: str | None = Field(default=None, max_length=16)
    count: int = Field(default=1, ge=1, le=5)
    seed: int | None = Field(default=None, ge=0)
    options: dict[str, Any] = Field(default_factory=dict)