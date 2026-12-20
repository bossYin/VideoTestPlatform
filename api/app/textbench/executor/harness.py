"""沙箱里运行的测试脚本（只依赖标准库，由 SubprocessExecutor 以 python -I 启动）。

从 stdin 读一个 JSON：{nonce, code, entry, setup, tests}，执行模型生成的代码，再逐条执行隐藏测试，
最后在 stdout 输出一行「nonce + 结果 JSON」。

在执行模型代码之前装上审计钩子（sys.addaudithook，装上后无法撤销），拒绝联网、写文件、
读平台目录以外的文件、启动子进程、加载 C 库等操作。这是尽力而为的一层防护，不是真正的安全边界；
生产环境应使用 Docker 沙箱（docs/11 · 11.5）。
"""

import builtins
import io
import json
import os
import sys

MAX_CAPTURE = 4096
MAX_ERROR = 300

BLOCKED_PREFIXES = (
    "socket.",
    "subprocess.",
    "os.system",
    "os.exec",
    "os.posix_spawn",
    "os.spawn",
    "os.fork",
    "os.forkpty",
    "os.startfile",
    "os.kill",
    "os.remove",
    "os.rmdir",
    "os.rename",
    "os.mkdir",
    "os.chmod",
    "os.chown",
    "os.link",
    "os.symlink",
    "os.truncate",
    "os.putenv",
    "os.unsetenv",
    "os.chdir",
    "shutil.",
    "ctypes.",
    "winreg.",
    "_winapi.",
    "msvcrt.",
    "urllib.",
    "webbrowser.",
    "code.__new__",
    "pty.",
    "signal.",
)
# 这几个事件要精确匹配：sys._getframemodulename 等同名前缀的事件在导入标准库时会用到
BLOCKED_EXACT = {"sys._getframe", "sys._current_frames", "sys.settrace", "sys.setprofile"}
WRITE_FLAGS = (
    os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC | getattr(os, "O_EXCL", 0)
)


class SandboxViolation(PermissionError):
    pass


class _Capture(io.TextIOBase):
    """收集模型代码的输出，超过上限就丢弃，防止死循环打印撑爆内存。"""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.size = 0

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        if self.size < MAX_CAPTURE:
            self.parts.append(text[: MAX_CAPTURE - self.size])
            self.size += len(text)
        return len(text)

    def text(self) -> str:
        return "".join(self.parts)


class raises:  # noqa: N801 - 测试里写成 with raises(ValueError): ...
    def __init__(self, *expected: type[BaseException]) -> None:
        self.expected = expected or (Exception,)

    def __enter__(self) -> "raises":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            names = "/".join(e.__name__ for e in self.expected)
            raise AssertionError(f"应当抛出 {names}，实际没有抛出")
        if issubclass(exc_type, self.expected) and not issubclass(exc_type, SandboxViolation):
            return True
        return False


def _allowed_roots(workdir: str) -> list[str]:
    roots = {sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix, workdir}
    return [os.path.normcase(os.path.realpath(r)) for r in roots if r]


def install_guard(workdir: str) -> None:
    roots = _allowed_roots(workdir)

    def readable(path: object) -> bool:
        if isinstance(path, int):
            return path in (0, 1, 2)
        try:
            full = os.path.normcase(os.path.realpath(os.fsdecode(path)))
        except Exception:
            return False
        return any(full == r or full.startswith(r + os.sep) for r in roots)

    def hook(event: str, args: tuple) -> None:
        if event == "open":
            path, mode, flags = (list(args) + [None, None, None])[:3]
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int) and flags & WRITE_FLAGS
            )
            if writing:
                raise SandboxViolation(f"沙箱禁止写文件：{path}")
            if not readable(path):
                raise SandboxViolation(f"沙箱禁止读取：{path}")
            return
        if event in BLOCKED_EXACT or event.startswith(BLOCKED_PREFIXES):
            raise SandboxViolation(f"沙箱禁止的操作：{event}")

    sys.addaudithook(hook)


def _describe(exc: BaseException) -> str:
    if isinstance(exc, AssertionError):
        text = str(exc).strip()
        return ("断言失败：" + text) if text else "断言失败"
    return f"{type(exc).__name__}: {exc}"


def run(payload: dict, workdir: str) -> dict:
    capture = _Capture()
    real_out, real_err = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = capture
    result: dict = {"status": "ok", "passed": 0, "total": len(payload.get("tests") or [])}
    failures: list[dict] = []
    try:
        install_guard(workdir)
        namespace: dict = {"__name__": "solution", "__builtins__": builtins}
        try:
            exec(compile(payload.get("code") or "", "solution.py", "exec"), namespace)
        except BaseException as exc:  # noqa: BLE001 - 模型代码可能抛出任何异常，包括 SystemExit
            result.update(status="error", error=("代码无法运行：" + _describe(exc))[:MAX_ERROR])
            return result
        entry = payload.get("entry")
        if entry and not callable(namespace.get(entry)):
            result.update(status="error", error=f"代码里没有函数 {entry}")
            return result
        setup = payload.get("setup") or ""
        for index, test in enumerate(payload.get("tests") or []):
            scope = dict(namespace)
            scope["raises"] = raises
            try:
                exec(compile(setup + "\n" + test, f"test_{index}.py", "exec"), scope)
            except BaseException as exc:  # noqa: BLE001
                failures.append({"index": index, "error": _describe(exc)[:MAX_ERROR]})
            else:
                result["passed"] += 1
        return result
    finally:
        sys.stdout, sys.stderr = real_out, real_err
        result["failures"] = failures[:20]
        # 全部失败测试的序号（failures 只留前 20 条详情），按组给分要用
        result["failed"] = [f["index"] for f in failures]
        result["output"] = capture.text()[:MAX_CAPTURE]


def main() -> None:
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    nonce = payload.pop("nonce")
    out = sys.stdout
    result = run(payload, os.getcwd())
    out.reconfigure(encoding="utf-8")
    out.write("\n" + nonce + json.dumps(result, ensure_ascii=False) + "\n")
    out.flush()


if __name__ == "__main__":
    main()
