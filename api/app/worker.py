from __future__ import annotations

import asyncio
import os

import httpx

from .core.config import settings
from .core.db import SessionLocal, init_db
from .services.runner import claim_one, log, recover_stale, run_job
from .textbench.runner import claim_text_one, recover_stale_text, run_text_job


async def main() -> None:
    await init_db()
    recovered = await recover_stale() + await recover_stale_text()
    worker_id = f"w_{os.getpid()}"
    log(f"启动 {worker_id}，恢复 {recovered} 条在途任务，最大并发 {settings.max_tasks}")

    sems: dict[int, asyncio.Semaphore] = {}
    limits: dict[int, int] = {}
    # task -> provider_id；视频与文本任务一起计数，平台并发上限两边共用
    running: dict[asyncio.Task, int] = {}
    # 视频和文本轮流优先领取，避免一边的大批次长时间占满
    prefer_text = False
    suites: dict = {}

    async with httpx.AsyncClient() as http:
        try:
            while True:
                running = {task: pid for task, pid in running.items() if not task.done()}
                while len(running) < settings.max_tasks:
                    in_flight: dict[int, int] = {}
                    for pid in running.values():
                        in_flight[pid] = in_flight.get(pid, 0) + 1
                    saturated = {pid for pid, n in in_flight.items() if n >= limits.get(pid, 1)}
                    claim = None
                    is_text = False
                    async with SessionLocal() as session:
                        for text_first in (prefer_text, not prefer_text):
                            if text_first:
                                claim = await claim_text_one(session, worker_id, saturated)
                            else:
                                claim = await claim_one(session, worker_id, saturated)
                            if claim is not None:
                                is_text = text_first
                                break
                    if claim is None:
                        break
                    prefer_text = not prefer_text
                    # 并发数在设置页修改后，下次领取即生效
                    if limits.get(claim.provider_id) != claim.concurrency:
                        limits[claim.provider_id] = claim.concurrency
                        sems[claim.provider_id] = asyncio.Semaphore(claim.concurrency)
                    sem = sems[claim.provider_id]
                    log(f"领取 {claim.job_id}（平台 {claim.provider_id}）")
                    if is_text:
                        task = asyncio.create_task(run_text_job(claim, http, sem, suites))
                    else:
                        task = asyncio.create_task(run_job(claim, http, sem))
                    running[task] = claim.provider_id
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            pass
        finally:
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log("已停止")
