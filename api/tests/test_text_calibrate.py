"""出题校准：区分度分析、校准档位、参考答案自检命令、校准批次端到端。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.core.config import settings
from app.textbench import calibrate
from app.textbench.calibrate import Sample, analyze
from app.textbench.suite import BUILTIN_DIR, CALIBRATE_SAMPLES, CALIBRATE_TIER, get_suite

from .fakes_text import FakeTextRelay, RelayRouter
from .test_text_batches import REF_HOST, TARGET_HOST, code_responder, run_all, setup_channels

CHANNELS = [{"key": "a", "label": "强"}, {"key": "b", "label": "弱"}]


def samples(probe_id: str, a: list[float | None], b: list[float | None]) -> list[Sample]:
    return [Sample(probe_id, "a", s) for s in a] + [Sample(probe_id, "b", s) for s in b]


def verdicts(result: dict) -> dict[str, str]:
    return {i["probe_id"]: i["verdict"] for i in result["items"]}


def test_analyze_classifies_items():
    data = (
        samples("keep", [1, 1, 1, 1, 0], [0, 0, 1, 0, 0])
        + samples("easy", [1] * 5, [1, 1, 1, 1, 1])
        + samples("hard", [0] * 5, [0] * 5)
        + samples("flat", [1, 1, 0, 0, 1], [1, 0, 0, 1, 0])
        + samples("one", [1, 1], [None, None])
    )
    meta = {
        p: {"type": "spec", "difficulty": "medium"} for p in ("easy", "hard", "keep", "flat", "one")
    }
    result = analyze(data, CHANNELS, meta)
    assert verdicts(result) == {
        "keep": "keep",
        "easy": "too_easy",
        "hard": "too_hard",
        "flat": "low_spread",
        "one": "insufficient",
    }
    # 保留的题排在最前面
    assert result["items"][0]["probe_id"] == "keep"
    keep = result["items"][0]
    assert keep["rates"] == {"a": 0.8, "b": 0.2}
    assert keep["spread"] == 0.6
    assert result["counts"]["keep"] == 1
    assert result["channels"][0]["mean"] is not None
    one = next(i for i in result["items"] if i["probe_id"] == "one")
    assert one["rates"]["b"] is None and one["spread"] is None


def test_analyze_orders_kept_items_by_spread():
    data = samples("small", [1, 1, 1, 1, 0], [1, 0, 0, 1, 0]) + samples("big", [1] * 5, [0] * 5)
    result = analyze(data, CHANNELS, {"small": {}, "big": {}})
    assert [i["probe_id"] for i in result["items"]] == ["big", "small"]


def test_calibrate_tier_is_builtin_for_suites_with_code():
    suite = get_suite("default")
    assert CALIBRATE_TIER in suite.all_tiers()
    chosen = suite.select(CALIBRATE_TIER)
    assert {i.category for i, _ in chosen} == {"code"}
    assert all(n == CALIBRATE_SAMPLES for _, n in chosen)
    assert len(chosen) == len(suite.items["code"])


def test_check_command_on_default_suite(capsys):
    assert calibrate.main(["check", "default"]) == 0
    out = capsys.readouterr().out
    assert "code/parse-duration" in out
    assert "0 道没有通过" in out
    assert "tools/track-order" in out


def test_check_command_reports_wrong_solution(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    root = tmp_path / "suites" / "broken-code"
    (root / "code").mkdir(parents=True)
    (root / "suite.yaml").write_text(
        "tiers:\n  quick:\n    categories:\n      code: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    (root / "code" / "a.yaml").write_text(
        "items:\n"
        "  - id: wrong\n    prompt: p\n    tests: ['assert f() == 1']\n"
        "    solution: 'def f():\\n    return 2\\n'\n"
        "  - id: none\n    prompt: p\n    tests: ['assert True']\n",
        encoding="utf-8",
    )
    rows = {r["probe_id"]: r for r in calibrate.check_suite("broken-code")}
    assert rows["code/wrong"]["status"] == "failed"
    assert rows["code/none"]["status"] == "no_solution"
    assert calibrate.main(["check", "broken-code"]) == 1


def test_check_command_usage():
    assert calibrate.main([]) == 2


# ---------------- 校准批次端到端 ----------------

CAL_SUITE = "calibrate-mini"


@pytest.fixture
def mini_suite():
    root = Path(settings.data_dir) / "suites" / CAL_SUITE
    (root / "code").mkdir(parents=True, exist_ok=True)
    shutil.copy(BUILTIN_DIR / "default" / "code" / "spec.yaml", root / "code" / "spec.yaml")
    (root / "suite.yaml").write_text(
        "name: 校准小题库\ntiers:\n  quick:\n    categories:\n      code: {count: 1, samples: 1}\n",
        encoding="utf-8",
    )
    yield
    shutil.rmtree(root, ignore_errors=True)


async def test_calibration_batch_reports_discrimination(mini_suite, admin_client, session):
    suites = (await admin_client.get("/api/text/suites")).json()
    mini = next(s for s in suites if s["id"] == CAL_SUITE)
    assert {t["key"] for t in mini["tiers"]} == {"quick", CALIBRATE_TIER}

    ids = await setup_channels(admin_client)
    # 只选目标通道：校准批次不自动带参照
    resp = await admin_client.post(
        "/api/text/batches",
        json={
            "model_ids": [ids["target"], ids["ref"]],
            "suite_id": CAL_SUITE,
            "tier": CALIBRATE_TIER,
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["references"] == 0
    assert resp.json()["job_count"] == 3 * CALIBRATE_SAMPLES * 2
    batch_id = resp.json()["batch_id"]

    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=code_responder(correct=True)),
            TARGET_HOST: FakeTextRelay(responder=code_responder(correct=False)),
        }
    )
    await run_all(router, session)
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    cal = report["calibration"]
    assert cal["counts"]["keep"] == 3
    item = cal["items"][0]
    assert item["rates"] == {str(ids["ref"]): 1.0, str(ids["target"]): 0.0}
    assert item["type"] == "spec"
    labels = {c["key"]: c["label"] for c in cal["channels"]}
    assert labels[str(ids["ref"])] == "平台 ref / ds-ref"


async def test_normal_batch_has_no_calibration(admin_client):
    ids = await setup_channels(admin_client, with_reference=False)
    resp = await admin_client.post(
        "/api/text/batches", json={"model_ids": [ids["target"]], "suite_id": "default"}
    )
    report = (await admin_client.get(f"/api/text/batches/{resp.json()['batch_id']}")).json()
    assert report["calibration"] is None
