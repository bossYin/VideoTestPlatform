"""子进程沙箱：python -I 运行 harness.py，代码和测试通过 stdin 传入。

隔离措施：
- `python -I`：忽略 PYTHON* 环境变量和用户 site-packages，只能用标准库；
- 临时空目录作为工作目录，结束后删除；环境变量清空（Windows 只保留启动必需的 SYSTEMROOT）；
- 超时直接杀掉进程；审计钩子禁止了创建子进程，所以不会留下孤儿进程；
- 审计钩子禁止联网、写文件、读平台目录以外的文件、加载 C 库；
- Linux / macOS 上再用 setrlimit 限制内存、CPU 时间，并禁止写文件。

这是尽力而为的隔离，适合本地开发和 CI；生产环境应使用 Docker 沙箱。
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import ExecResult

HARNESS = Path(__file__).with_name("harness.py")
MEMORY_LIMIT = 1024 * 1024 * 1024
MAX_STDOUT = 256 * 1024


def _limit_resources(cpu_seconds: int) -> None:  # pragma: no cover - 只在 POSIX 子进程里执行
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


class SubprocessExecutor:
    name = "subprocess"

    def __init__(self, timeout_s: float = 10, python: str | None = None) -> None:
        self.timeout_s = timeout_s
        self.python = python or sys.executable

    def _env(self) -> dict[str, str]:
        env: dict[str, str] = {}
        if os.name == "nt":
            for key in ("SYSTEMROOT", "SystemRoot"):
                if key in os.environ:
                    env[key] = os.environ[key]
        return env

    def run(
        self, code: str, tests: list[str], *, entry: str | None = None, setup: str = ""
    ) -> ExecResult:
        nonce = "@@VTP-" + secrets.token_hex(16) + "@@"
        payload = json.dumps(
            {"nonce": nonce, "code": code, "entry": entry, "setup": setup, "tests": tests},
            ensure_ascii=False,
        ).encode("utf-8")
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:  # pragma: no cover - CI 在 Linux 上覆盖
            cpu = int(self.timeout_s) + 1
            kwargs["preexec_fn"] = lambda: _limit_resources(cpu)
            kwargs["start_new_session"] = True

        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="vtp-sandbox-") as workdir:
            try:
                proc = subprocess.run(
                    [self.python, "-I", "-S", "-B", str(HARNESS)],
                    input=payload,
                    capture_output=True,
                    cwd=workdir,
                    env=self._env(),
                    timeout=self.timeout_s,
                    check=False,
                    **kwargs,
                )
            except subprocess.TimeoutExpired:
                return ExecResult(
                    status="timeout",
                    total=len(tests),
                    error=f"运行超过 {self.timeout_s:g} 秒，已终止",
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
        duration = int((time.monotonic() - started) * 1000)
        stdout = proc.stdout[-MAX_STDOUT:].decode("utf-8", errors="replace")
        marker = stdout.rfind(nonce)
        if marker < 0:
            stderr = proc.stderr[-2000:].decode("utf-8", errors="replace").strip()
            return ExecResult(
                status="crash",
                total=len(tests),
                error=f"沙箱进程异常退出（退出码 {proc.returncode}）"
                + (f"：{stderr.splitlines()[-1]}" if stderr else ""),
                duration_ms=duration,
            )
        data = json.loads(stdout[marker + len(nonce) :].strip().splitlines()[0])
        return ExecResult(
            status=data.get("status", "crash"),
            passed=int(data.get("passed") or 0),
            total=int(data.get("total") or len(tests)),
            failures=list(data.get("failures") or []),
            failed=[int(i) for i in data.get("failed") or []],
            error=data.get("error"),
            output=str(data.get("output") or ""),
            duration_ms=duration,
        )
