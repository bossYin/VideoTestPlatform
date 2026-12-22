"""上游超时：跑到中转时长上限才断的调用不重试、记 0 分，和普通调用失败分开。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.orm import Batch, TextJob, TextScore
from app.textbench import timeouts
from app.textbench.probes import code, long_context, tools
from app.textbench.timeouts import UPSTREAM_TIMEOUT, hit_limit, job_score

from .fakes_text import FakeTextRelay, RelayRouter, openai_stream
from .test_text_batches import TARGET_HOST, create, run_all, setup_channels

SUITE = "timeout-code"
FAILED = {"error": {"message": "Upstream failed to complete the request"}}


@pytest.fixture(autouse=True, scope="module")
def two_code_items():
    root = Path(settings.data_dir) / "suites" / SUITE
    root.mkdir(parents=True, exist_ok=True)
    (root / "suite.yaml").write_text(
        "name: 两道代码题\ntiers:\n  quick:\n    categories:\n"
        "      code: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    items = "".join(
        f"- id: {name}\n  type: algo\n  difficulty: {level}\n  entry: f\n"
        f"  prompt: 题目 {name}\n  tests: ['assert f() == 1']\n"
        for name, level in (("easy-one", "easy"), ("hard-one", "hard"))
    )
    (root / "code.yaml").write_text("items:\n" + items, encoding="utf-8")
    yield
    shutil.rmtree(root, ignore_errors=True)


def respond(body: dict):
    """简单题答对，难题每次都由上游报错。"""
    if "hard-one" in body["messages"][-1]["content"]:
        return 500, FAILED
    return 200, openai_stream("```python\ndef f():\n    return 1\n```", model=body["model"])


async def run_batch(client, session) -> tuple[str, FakeTextRelay, TextJob]:
    ids = await setup_channels(client, with_reference=False)
    resp = await create(client, [ids["target"]], suite_id=SUITE)
    assert resp.status_code == 201, resp.text
    batch_id = resp.json()["batch_id"]
    relay = FakeTextRelay(responder=respond)
    await run_all(RelayRouter({TARGET_HOST: relay}), session)
    session.expire_all()
    job = await session.scalar(
        select(TextJob).where(TextJob.batch_id == batch_id, TextJob.probe_id == "code/hard-one")
    )
    return batch_id, relay, job


def test_only_long_retryable_failures_count():
    assert hit_limit(900.8, retryable=True, code="PROVIDER_ERROR")
    assert not hit_limit(210, retryable=True, code="PROVIDER_ERROR")
    assert not hit_limit(900.8, retryable=False, code="PROVIDER_AUTH")
    assert not hit_limit(900.8, retryable=True, code="PROVIDER_RATE_LIMIT")


async def test_upstream_timeout_scores_zero_without_retry(admin_client, session, monkeypatch):
    monkeypatch.setattr(timeouts, "UPSTREAM_LIMIT_S", 0)
    batch_id, relay, job = await run_batch(admin_client, session)

    assert len(relay.requests) == 2  # 两道题各一次，没有重试
    assert (job.status, job.error_code, job.retry_count) == ("failed", UPSTREAM_TIMEOUT, 0)
    assert job.score == 0.0 and job.latency_ms is not None
    assert "Upstream failed" in job.error_msg
    assert (await session.get(Batch, batch_id)).status == "partial"

    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    summary = report["channels"][0]["code"]
    assert summary["score"] == 50.0
    assert (summary["items_graded"], summary["items_total"]) == (2, 2)
    assert summary["by_difficulty"] == {"easy": 100.0, "hard": 0.0}
    assert summary["statuses"]["upstream_timeout"] == 1
    assert report["channels"][0]["perf"]["errors"] == {UPSTREAM_TIMEOUT: 1}
    row = await session.scalar(select(TextScore).where(TextScore.batch_id == batch_id))
    assert row.scores_json["code"]["rates"] == {"code/easy-one": 1.0, "code/hard-one": 0.0}


async def test_quick_failure_is_still_retried_and_left_out(admin_client, session):
    batch_id, relay, job = await run_batch(admin_client, session)

    assert len(relay.requests) == 1 + 3
    assert (job.error_code, job.retry_count, job.score) == ("PROVIDER_ERROR", 2, None)
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    summary = report["channels"][0]["code"]
    assert summary["score"] == 100.0
    assert (summary["items_graded"], summary["items_total"]) == (1, 2)
    assert summary["statuses"]["upstream_timeout"] == 0


def test_job_score():
    assert job_score(TextJob(status="succeeded", score=0.5)) == 0.5
    assert job_score(TextJob(status="failed", error_code=UPSTREAM_TIMEOUT)) == 0.0
    assert job_score(TextJob(status="failed", error_code="PROVIDER_ERROR")) is None
    assert job_score(TextJob(status="running", error_code="PROVIDER_ERROR")) is None


def test_summaries_count_timeouts():
    grade = {"type": "single", "difficulty": "hard", "status": "upstream_timeout"}
    rows = [("a", 1.0, {"type": "single", "difficulty": "hard"}), ("a", 0.0, grade)]
    assert tools.summarize(rows)["upstream_timeouts"] == 1
    assert tools.summarize(rows)["score"] == 50.0
    assert code.summarize(rows)["statuses"]["upstream_timeout"] == 1

    row = {"probe_id": "l", "length": "8k", "position": "start", "target": 8000}
    data = long_context.summarize([{**row, "score": 0.0, "error_code": UPSTREAM_TIMEOUT}])
    assert data["score"] == 0.0
    assert data["lengths"][0]["errors"] == {UPSTREAM_TIMEOUT: 1}
    assert data["effective"] is None
