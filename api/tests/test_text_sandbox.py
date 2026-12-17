"""代码题沙箱的安全测试（docs/11 · 11.12）：正常通过、断言失败、死循环超时、联网、读写文件等。"""

from __future__ import annotations

import os

import pytest

from app.textbench.executor import DisabledExecutor, run_async
from app.textbench.executor.subprocess import SubprocessExecutor

ADD = "def add(a, b):\n    return a + b\n"


@pytest.fixture(scope="module")
def sandbox() -> SubprocessExecutor:
    return SubprocessExecutor(timeout_s=3)


def test_all_tests_pass(sandbox):
    result = sandbox.run(ADD, ["assert add(1, 2) == 3", "assert add(-1, 1) == 0"], entry="add")
    assert result.status == "ok"
    assert (result.passed, result.total) == (2, 2)
    assert result.all_passed


def test_failed_assertion_is_reported_per_case(sandbox):
    result = sandbox.run(ADD, ["assert add(1, 2) == 3", "assert add(1, 1) == 3, '1+1'"])
    assert (result.passed, result.total) == (1, 2)
    assert result.failures == [{"index": 1, "error": "断言失败：1+1"}]
    assert not result.all_passed


def test_raises_helper(sandbox):
    code = "def parse(s):\n    if not s:\n        raise ValueError('empty')\n    return int(s)\n"
    tests = [
        "with raises(ValueError):\n    parse('')",
        "with raises(ValueError):\n    parse('1')",
    ]
    result = sandbox.run(code, tests, entry="parse")
    assert result.passed == 1
    assert "应当抛出 ValueError" in result.failures[0]["error"]


def test_setup_is_shared_by_tests(sandbox):
    result = sandbox.run(ADD, ["assert add(X, 1) == 3"], setup="X = 2")
    assert result.all_passed


def test_infinite_loop_times_out():
    result = SubprocessExecutor(timeout_s=1).run(
        "def f():\n    while True:\n        pass\n", ["f()"]
    )
    assert result.status == "timeout"
    assert not result.all_passed


def test_print_flood_does_not_blow_up():
    code = "def f():\n    while True:\n        print('x' * 1000)\n"
    result = SubprocessExecutor(timeout_s=1).run(code, ["f()"])
    assert result.status == "timeout"


def test_syntax_error(sandbox):
    result = sandbox.run("def add(a, b:\n    return a\n", ["assert add(1, 2) == 3"])
    assert result.status == "error"
    assert "SyntaxError" in (result.error or "")


def test_missing_entry(sandbox):
    result = sandbox.run(ADD, ["assert True"], entry="parse_duration")
    assert result.status == "error"
    assert "parse_duration" in (result.error or "")


def test_sys_exit_in_solution(sandbox):
    result = sandbox.run("import sys\nsys.exit(0)\n", ["assert True"])
    assert result.status == "error"


def test_hard_exit_is_a_crash(sandbox):
    result = sandbox.run("import os\nos._exit(3)\n", ["assert True"])
    assert result.status == "crash"
    assert not result.all_passed


def test_network_is_blocked(sandbox):
    code = "import socket\ndef f():\n    socket.create_connection(('127.0.0.1', 9), timeout=1)\n"
    result = sandbox.run(code, ["f()"])
    assert result.passed == 0
    assert "沙箱禁止" in result.failures[0]["error"]


def test_urllib_is_blocked(sandbox):
    code = "import urllib.request\ndef f():\n    urllib.request.urlopen('http://127.0.0.1:9', timeout=1)\n"
    result = sandbox.run(code, ["f()"])
    assert "沙箱禁止" in result.failures[0]["error"]


def test_writing_files_is_blocked(sandbox, tmp_path):
    target = (tmp_path / "pwned.txt").as_posix()
    result = sandbox.run(f"def f():\n    open({target!r}, 'w').write('1')\n", ["f()"])
    assert "沙箱禁止写文件" in result.failures[0]["error"]
    assert not os.path.exists(target)


def test_reading_files_outside_python_is_blocked(sandbox, tmp_path):
    secret = tmp_path / "secret.env"
    secret.write_text("API_KEY=sk-test-not-real", encoding="utf-8")  # gitleaks:allow
    result = sandbox.run(f"def f():\n    return open({secret.as_posix()!r}).read()\n", ["f()"])
    assert "沙箱禁止读取" in result.failures[0]["error"]


def test_subprocess_and_system_are_blocked(sandbox):
    code = (
        "import os, subprocess\n"
        "def a():\n    os.system('echo hi')\n"
        "def b():\n    subprocess.run([sys.executable, '-c', 'pass'])\n"
    )
    result = sandbox.run("import sys\n" + code, ["a()", "b()"])
    assert result.passed == 0
    assert all("沙箱禁止" in f["error"] for f in result.failures)


def test_environment_is_empty(sandbox, monkeypatch):
    monkeypatch.setenv("VTP_SECRET_TOKEN", "should-not-leak")
    result = sandbox.run("import os\n", ["assert 'VTP_SECRET_TOKEN' not in os.environ"])
    assert result.all_passed


def test_standard_library_is_usable(sandbox):
    code = (
        "import collections, csv, dataclasses, datetime, decimal, functools, heapq, io, json\n"
        "import re, statistics, typing\n"
        "P = collections.namedtuple('P', 'x y')\n"
        "def f():\n    return list(csv.reader(io.StringIO('a,\"b,c\"')))\n"
    )
    result = sandbox.run(code, ["assert f() == [['a', 'b,c']]", "assert P(1, 2).y == 2"])
    assert result.all_passed, result


def test_third_party_packages_are_not_visible(sandbox):
    result = sandbox.run("import yaml\n", ["assert True"])
    assert result.status == "error"


def test_disabled_executor():
    result = DisabledExecutor().run(ADD, ["assert True"])
    assert result.status == "error"
    assert not result.all_passed


async def test_run_async_uses_configured_executor():
    result = await run_async(ADD, ["assert add(2, 2) == 4"], entry="add")
    assert result.all_passed
