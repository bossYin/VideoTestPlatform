from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    protocol: Literal["baidu_vod"] = "baidu_vod"
    base_url: str = Field(min_length=8, max_length=255)
    api_key: str = Field(min_length=8, max_length=4096)
    concurrency: int = Field(default=3, ge=1, le=20)
    timeout_s: int = Field(default=900, ge=60, le=3600)
    enabled: bool = True


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_url: str | None = Field(default=None, min_length=8, max_length=255)
    api_key: str | None = Field(default=None, min_length=8, max_length=4096)
    concurrency: int | None = Field(default=None, ge=1, le=20)
    timeout_s: int | None = Field(default=None, ge=60, le=3600)
    enabled: bool | None = None


class ModelCreate(BaseModel):
    alias: str = Field(min_length=1, max_length=64)
    upstream_model: str = Field(min_length=1, max_length=128)
    price_per_run: float = Field(default=0, ge=0)
    price_unit: Literal["run", "second"] = "run"
    ratios: list[str] = Field(default_factory=lambda: ["16:9", "9:16", "1:1"])
    durations: list[int] = Field(default_factory=lambda: [5, 10])
    resolutions: list[str] = Field(default_factory=lambda: ["720p"])
    param_style: Literal["body", "prompt_suffix"] = "body"
    enabled: bool = True


class ModelUpdate(BaseModel):
    alias: str | None = Field(default=None, min_length=1, max_length=64)
    upstream_model: str | None = Field(default=None, min_length=1, max_length=128)
    price_per_run: float | None = Field(default=None, ge=0)
    price_unit: Literal["run", "second"] | None = None
    ratios: list[str] | None = None
    durations: list[int] | None = None
    resolutions: list[str] | None = None
    param_style: Literal["body", "prompt_suffix"] | None = None
    enabled: bool | None = None