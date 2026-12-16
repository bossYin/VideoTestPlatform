from __future__ import annotations

from pydantic import BaseModel, Field


class ReviewIn(BaseModel):
    dims: dict[str, int]
    comment: str | None = Field(default=None, max_length=500)
