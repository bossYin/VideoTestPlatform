from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from ..core.db import SessionLocal
from ..core.errors import AppError
from ..deps import get_current_user
from ..models.orm import Batch, Job, User

router = APIRouter()

TERMINAL = {"done", "partial", "cancelled"}


def _event(name: str, data: dict, event_id: int) -> str:
    return (
        f"id: {event_id}\n"
        f"event: {name}\n"
        f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
    )


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _job_payload(job: Job) -> dict:
    return {
        "job_id": job.id,
        "status": job.status,
        "latency_ms": job.latency_ms,
        "submitted_at": _iso(job.submitted_at),
        "error_code": job.error_code,
        "updated_at": _iso(job.updated_at),
    }


async def _stream(request: Request, batch_id: str):
    since = datetime.utcnow() - timedelta(seconds=3)
    sequence = 0
    last_ping = time.monotonic()

    while True:
        if await request.is_disconnected():
            return

        async with SessionLocal() as session:
            jobs = (
                await session.scalars(
                    select(Job)
                    .where(Job.batch_id == batch_id, Job.updated_at > since)
                    .order_by(Job.updated_at, Job.id)
                )
            ).all()
            batch = await session.get(Batch, batch_id)

        for job in jobs:
            sequence += 1
            if job.updated_at and job.updated_at > since:
                since = job.updated_at
            yield _event("job.updated", _job_payload(job), sequence)

        if batch is None:
            return
        if batch.status in TERMINAL and not jobs:
            sequence += 1
            yield _event(
                "batch.updated",
                {"batch_id": batch.id, "status": batch.status},
                sequence,
            )
            return

        if time.monotonic() - last_ping > 15:
            yield "event: ping\ndata: {}\n\n"
            last_ping = time.monotonic()

        await asyncio.sleep(1)


@router.get("")
async def events(
    request: Request,
    batch_id: str = Query(min_length=1),
    _user: User = Depends(get_current_user),
) -> StreamingResponse:
    async with SessionLocal() as session:
        batch = await session.get(Batch, batch_id)
        if batch is None:
            raise AppError("NOT_FOUND", "批次不存在", 404)

    return StreamingResponse(
        _stream(request, batch_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )