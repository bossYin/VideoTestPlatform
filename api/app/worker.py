from __future__ import annotations

import asyncio
import os

import httpx

from .core.config import settings
from .core.db import SessionLocal, init_db
from .services.runner import claim_one, log, recover_stale, run_job


async def main() -> None:
    await init_db()
    recovered = await recover_stale()
    worker_id = f"w_{os.getpid()}"
    log(f"启动 {worker_id}，恢复 {recovered} 条在途任务，最大并发 {settings.max_tasks}")

    sems: dict[int, asyncio.Semaphore] = {}
    running: set[asyncio.Task] = set()

    async with httpx.AsyncClient() as http:
        try:
            while True:
                running = {task for task in running if not task.done()}
                while len(running) < settings.max_tasks:
                    async with SessionLocal() as session:
                        claim = await claim_one(session, worker_id)
                    if claim is None:
                        break
                    sem = sems.setdefault(
                        claim.provider_id, asyncio.Semaphore(claim.concurrency)
                    )
                    log(f"领取 {claim.job_id}（平台 {claim.provider_id}）")
                    running.add(asyncio.create_task(run_job(claim, http, sem)))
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