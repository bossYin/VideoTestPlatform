"""代码题沙箱（docs/11 · 11.5「执行沙箱」）。

模型生成的代码不可信，必须隔离运行。接口只有一个 run()，实现可替换：
    subprocess  python -I 子进程 + 临时目录 + 清空环境变量 + 超时 + 审计钩子，用于本地开发和 CI
    docker      容器隔离（部署时实现）
    off         关闭代码题
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from ...core.config import settings


@dataclass
class ExecResult:
    # ok：代码跑完了（不代表测试都过了）；error：代码本身无法运行；timeout；crash：沙箱进程异常退出
    status: str
    passed: int = 0
    total: int = 0
    failures: list[dict[str, Any]] = field(default_factory=list)
    # 全部失败测试的序号；failures 只带前 20 条的详情
    failed: list[int] = field(default_factory=list)
    error: str | None = None
    output: str = ""
    duration_ms: int = 0

    @property
    def all_passed(self) -> bool:
        return self.status == "ok" and self.total > 0 and self.passed == self.total


class Executor(Protocol):
    name: str

    def run(
        self, code: str, tests: list[str], *, entry: str | None = None, setup: str = ""
    ) -> ExecResult: ...


class DisabledExecutor:
    name = "off"

    def run(
        self, code: str, tests: list[str], *, entry: str | None = None, setup: str = ""
    ) -> ExecResult:
        return ExecResult(status="error", total=len(tests), error="代码题沙箱已关闭")


@functools.lru_cache
def get_executor() -> Executor:
    kind = settings.code_executor.strip().lower()
    if kind == "subprocess":
        from .subprocess import SubprocessExecutor

        return SubprocessExecutor(timeout_s=settings.code_timeout_s)
    if kind == "off":
        return DisabledExecutor()
    raise ValueError(f"未知的代码题沙箱：{settings.code_executor}（可选 subprocess / off）")


_slots: asyncio.Semaphore | None = None


async def run_async(
    code: str, tests: list[str], *, entry: str | None = None, setup: str = ""
) -> ExecResult:
    """在线程里跑沙箱，并限制同时运行的个数，避免占满 CPU、卡住 worker 的事件循环。"""
    return await in_slot(get_executor().run, code, tests, entry=entry, setup=setup)


async def in_slot[T](func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """在线程里执行一次沙箱相关的调用，和 run_async 共用同时运行个数的限制。"""
    global _slots
    if _slots is None:
        _slots = asyncio.Semaphore(max(1, settings.code_max_parallel))
    async with _slots:
        return await asyncio.to_thread(func, *args, **kwargs)
