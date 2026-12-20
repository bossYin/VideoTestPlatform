"""SVG 绘图题（鹈鹕测试）：提取、清洗、判分，以及报告里的画廊。"""

from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from app.core.config import settings
from app.textbench.adapters.base import ChatResult
from app.textbench.probes.svg import SvgProbe, extract_svg, sanitize
from app.textbench.suite import BUILTIN_DIR, ProbeItem, SuiteError, get_suite

from .fakes_text import FakeTextRelay, RelayRouter, openai_stream
from .test_text_batches import REF_HOST, TARGET_HOST, create, run_all, setup_channels

ITEM = ProbeItem("svg/pelican-bicycle", "svg", {"title": "鹈鹕骑自行车", "prompt": "draw"})
CIRCLE = '<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4" fill="orange"/></svg>'


def grade(content: str, finish: str = "stop"):
    return SvgProbe().grade(ITEM, ChatResult(content=content, finish_reason=finish))


def test_extract_from_markdown_fence():
    text = f"好的，这是图：\n```svg\n{CIRCLE}\n```\n希望你喜欢"
    assert extract_svg(text) == CIRCLE
    assert extract_svg("<svg><rect/>") is None
    assert extract_svg("没有图") is None


def test_grade_valid_adds_namespace():
    score, data = grade(CIRCLE)
    assert score is None
    assert data["valid"] is True
    assert data["elements"] == 2
    root = ET.fromstring(data["svg"])
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    # 补上的是默认命名空间，序列化后没有 ns0: 前缀
    assert data["svg"].startswith('<svg xmlns="http://www.w3.org/2000/svg"')
    assert "ns0" not in data["svg"]


def test_grade_errors():
    assert grade("<svg><rect>", finish="length")[1] == {"valid": False, "error": "truncated"}
    assert grade("我画不了")[1] == {"valid": False, "error": "no_svg"}
    bad = grade("<svg><rect></svg>")[1]
    assert bad["valid"] is False and bad["error"] == "invalid_xml"
    bomb = '<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg>&a;</svg>'
    assert sanitize(bomb)[1]["error"] == "doctype"
    assert sanitize("<svg>" + "x" * 400_000 + "</svg>")[1]["error"] == "too_large"


def test_sanitize_removes_scripts_and_links():
    svg = (
        '<svg xmlns:xlink="http://www.w3.org/1999/xlink" onload="alert(1)">'
        "<script>alert(1)</script>"
        '<foreignObject><div xmlns="http://www.w3.org/1999/xhtml">hi</div></foreignObject>'
        '<a href="javascript:alert(1)"><rect width="1" height="1" onclick="x()"/></a>'
        '<image xlink:href="https://evil.test/a.png"/>'
        '<use xlink:href="#shape"/>'
        '<rect style="fill:url(http://evil.test/x)"/>'
        "</svg>"
    )
    cleaned, info = sanitize(svg)
    assert cleaned is not None
    lowered = cleaned.lower()
    for bad in ("script", "foreignobject", "onload", "onclick", "javascript:", "evil.test"):
        assert bad not in lowered, bad
    # 文档内引用保留
    assert 'href="#shape"' in cleaned
    assert info["removed"] == 7


def test_undeclared_xlink_is_fixed():
    _, data = grade('<svg><use xlink:href="#a"/></svg>')
    assert data["valid"] is True


def test_default_suite_has_pelican():
    suite = get_suite("default")
    ids = [item.probe_id for item in suite.items["svg"]]
    assert ids[0] == "svg/pelican-bicycle" and len(ids) == 3
    quick = [item.probe_id for item, _ in suite.select("quick") if item.category == "svg"]
    assert quick == ["svg/pelican-bicycle"]
    full = {item.probe_id: n for item, n in suite.select("full") if item.category == "svg"}
    assert full == {pid: 1 for pid in ids}
    # 内置「绘图」档位：只画全部 SVG 题
    draw = [(item.category, n) for item, n in suite.select("draw")]
    assert draw == [("svg", 1)] * 3


def test_svg_item_requires_prompt():
    root = Path(settings.data_dir) / "suites" / "svg-bad"
    root.mkdir(parents=True, exist_ok=True)
    (root / "suite.yaml").write_text(
        "name: 坏题\ntiers: {quick: {categories: {svg: {count: all, samples: 1}}}}\n",
        encoding="utf-8",
    )
    (root / "svg.yaml").write_text("items:\n  - id: empty\n    title: 空\n", encoding="utf-8")
    try:
        with pytest.raises(SuiteError):
            get_suite("svg-bad")
    finally:
        shutil.rmtree(root, ignore_errors=True)


SUITE = "svg-only"


@pytest.fixture
def svg_suite():
    root = Path(settings.data_dir) / "suites" / SUITE
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy(BUILTIN_DIR / "default" / "svg.yaml", root / "svg.yaml")
    (root / "suite.yaml").write_text(
        "name: 只画图\ntiers:\n  full:\n    categories:\n      svg: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    yield
    shutil.rmtree(root, ignore_errors=True)


def drawer(svg: str):
    def respond(body: dict):
        usage = {"prompt_tokens": 30, "completion_tokens": 200}
        return 200, openai_stream(f"```svg\n{svg}\n```", model=body["model"], usage=usage)

    return respond


async def test_gallery_in_report(admin_client, session, svg_suite):
    ids = await setup_channels(admin_client)
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id=SUITE, tier="full")
    assert resp.status_code == 201, resp.text
    batch_id = resp.json()["batch_id"]
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
            TARGET_HOST: FakeTextRelay(responder=drawer("<svg><rect></svg>")),
        }
    )
    await run_all(router, session)
    # 画图题给了足够的输出长度和「只输出 SVG」的系统提示
    body = router.relays[REF_HOST].bodies()[0]
    assert body["max_tokens"] == 8192
    assert body["messages"][0]["role"] == "system"

    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    gallery = report["svg_gallery"]
    assert [g["probe_id"] for g in gallery] == [
        "svg/pelican-bicycle",
        "svg/capybara-scooter",
        "svg/octopus-piano",
    ]
    first = gallery[0]
    assert first["title"] == "鹈鹕骑自行车"
    assert first["prompt"].startswith("Generate an SVG of a pelican riding a bicycle.")
    assert "looping animation" in first["prompt"]
    # 参照排在最前
    assert [e["channel"] for e in first["entries"]] == [str(ids["ref"]), str(ids["target"])]
    ref, target = first["entries"]
    assert ref["valid"] is True and ref["svg"].startswith("<svg")
    assert target["valid"] is False and target["error"] == "invalid_xml" and target["svg"] is None
    # 不计入能力分
    assert report["comparison"] == {}
    for channel in report["channels"]:
        assert "svg" not in channel


async def test_draw_tier_writes_no_scores(admin_client, session):
    from sqlalchemy import select

    from app.models.orm import TextScore

    ids = await setup_channels(admin_client)
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="default", tier="draw")
    assert resp.status_code == 201, resp.text
    batch_id = resp.json()["batch_id"]
    assert resp.json()["job_count"] == 2 * 3
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
            TARGET_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
        }
    )
    await run_all(router, session)
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    assert report["status"] == "done"
    assert len(report["svg_gallery"]) == 3
    assert all(
        c["reasoning_unflagged"] is False and c["capped_jobs"] == 0 for c in report["channels"]
    )
    assert all(c["verdict"] is None for c in report["channels"])
    rows = (await session.scalars(select(TextScore).where(TextScore.batch_id == batch_id))).all()
    assert rows == []

    # 榜单画廊取每个通道最近一次画的图，原厂通道标出来排在前面
    drawn = (await admin_client.get("/api/text/leaderboard/drawings?suite_id=default")).json()
    keys = [c["key"] for c in drawn["channels"]]
    assert keys == [str(ids["ref"]), str(ids["target"])]
    ref = drawn["channels"][0]
    assert ref["original"] is True and ref["batch_id"] == batch_id
    assert drawn["channels"][1]["original"] is False
    assert [g["probe_id"] for g in drawn["items"]][0] == "svg/pelican-bicycle"
    assert len(drawn["items"][0]["entries"]) == 2
    empty = (await admin_client.get("/api/text/leaderboard/drawings?suite_id=nothing")).json()
    assert empty == {"channels": [], "items": [], "by_rating": []}

    # 画廊按题库版本分开：明确传当前版本一样；换了题库版本，旧版本的图不再出现
    from app.textbench.suite import get_suite

    current = get_suite("default").version
    same = await admin_client.get(
        "/api/text/leaderboard/drawings", params={"suite_id": "default", "version": current}
    )
    assert [c["key"] for c in same.json()["channels"]] == keys
    other = await admin_client.get(
        "/api/text/leaderboard/drawings", params={"suite_id": "default", "version": "000000000000"}
    )
    assert other.json() == {"channels": [], "items": [], "by_rating": []}
    from app.models.orm import Batch

    batch = await session.get(Batch, batch_id)
    batch.suite_version = "old"
    await session.commit()
    gone = (await admin_client.get("/api/text/leaderboard/drawings?suite_id=default")).json()
    assert gone["channels"] == []


async def test_drawings_with_channel_missing_canonical(admin_client, session):
    """没填标准模型的通道画过图，榜单画廊不能 500，按上游模型名归组。"""
    from app.models.orm import ProviderModel

    ids = await setup_channels(admin_client)
    target = await session.get(ProviderModel, ids["target"])
    target.canonical_model = None
    target.upstream_model = "deepseek-pro"
    await session.commit()

    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="default", tier="draw")
    assert resp.status_code == 201, resp.text
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
            TARGET_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
        }
    )
    await run_all(router, session)

    resp = await admin_client.get("/api/text/leaderboard/drawings?suite_id=default")
    assert resp.status_code == 200, resp.text
    channels = {c["key"]: c for c in resp.json()["channels"]}
    assert channels[str(ids["target"])]["canonical_model"] == "deepseek-pro"
    assert channels[str(ids["target"])]["original"] is False
    assert channels[str(ids["ref"])]["canonical_model"] == "deepseek-v3"
    assert channels[str(ids["ref"])]["original"] is True


def test_reasoning_budget_and_exhausted_error():
    from dataclasses import dataclass

    from app.textbench.probes.svg import DEFAULT_MAX_TOKENS, REASONING_MAX_TOKENS

    @dataclass
    class Model:
        upstream_model: str = "m"
        supports_tools: bool = True
        supports_reasoning: bool = False
        context_window: int | None = None

    item = get_suite("default").items["svg"][0]
    probe = SvgProbe()
    assert probe.build(item, Model()).max_tokens == DEFAULT_MAX_TOKENS
    assert (
        probe.build(item, Model(supports_reasoning=True)).max_tokens
        == REASONING_MAX_TOKENS
        == 65536
    )
    # 输出上限全用在思考上，正文为空
    thought = ChatResult(content="", reasoning="想了很久……", finish_reason="length")
    assert probe.grade(item, thought)[1]["error"] == "reasoning_exhausted"
    cut = ChatResult(content="<svg><rect", finish_reason="length")
    assert probe.grade(item, cut)[1]["error"] == "truncated"


async def test_report_flags_unticked_thinking_model(admin_client, session):
    ids = await setup_channels(admin_client)
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="default", tier="draw")
    batch_id = resp.json()["batch_id"]

    def thinker(body: dict):
        usage = {"prompt_tokens": 30, "completion_tokens": body["max_tokens"]}
        return 200, openai_stream(
            "", reasoning="想" * 50, finish="length", model=body["model"], usage=usage
        )

    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
            TARGET_HOST: FakeTextRelay(responder=thinker),
        }
    )
    await run_all(router, session)
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    target = next(c for c in report["channels"] if c["provider_model_id"] == ids["target"])
    assert target["reasoning_unflagged"] is True and target["capped_jobs"] == 3
    entry = next(
        e for e in report["svg_gallery"][0]["entries"] if e["channel"] == str(ids["target"])
    )
    assert entry["error"] == "reasoning_exhausted"


def test_detects_animation():
    smil = '<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"><animate attributeName="r" values="5;9;5" dur="1s" repeatCount="indefinite"/></circle></svg>'
    css = '<svg xmlns="http://www.w3.org/2000/svg"><style>@keyframes spin { to { transform: rotate(360deg) } } .w { animation: spin 1s infinite }</style><circle class="w" r="5"/></svg>'
    still = '<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>'
    assert sanitize(smil)[1]["animated"] is True
    assert sanitize(css)[1]["animated"] is True
    assert sanitize(still)[1]["animated"] is False
    # 用脚本做的动画会被删掉，不算动画
    scripted = '<svg xmlns="http://www.w3.org/2000/svg"><script>setInterval(()=>{},10)</script><circle r="5"/></svg>'
    cleaned, info = sanitize(scripted)
    assert info["animated"] is False and "script" not in cleaned


async def test_rate_drawings_and_sort_by_rating(admin_client, session):
    from app.models.orm import TextJob, TextReview, User

    ids = await setup_channels(admin_client)
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="default", tier="draw")
    batch_id = resp.json()["batch_id"]
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=drawer(CIRCLE)),
            TARGET_HOST: FakeTextRelay(responder=drawer("<svg><rect></svg>")),
        }
    )
    await run_all(router, session)
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    ref_entries = [g["entries"][0] for g in report["svg_gallery"]]
    target_entry = report["svg_gallery"][0]["entries"][1]
    assert all(e["job_id"] and e["rating"] is None and e["rating_count"] == 0 for e in ref_entries)

    # 打分、改分，再由另一个人打一次：图的分数取平均，my_score 是自己的
    job_id = ref_entries[0]["job_id"]
    first = await admin_client.put(f"/api/text/jobs/{job_id}/review", json={"score": 2})
    assert first.status_code == 200, first.text
    again = (await admin_client.put(f"/api/text/jobs/{job_id}/review", json={"score": 5})).json()
    assert again == {"job_id": job_id, "rating": 5, "rating_count": 1, "my_score": 5}
    other = User(username="rater", password_hash="x")
    session.add(other)
    await session.flush()
    session.add(TextReview(text_job_id=job_id, user_id=other.id, score=4))
    await session.commit()
    await admin_client.put(f"/api/text/jobs/{ref_entries[1]['job_id']}/review", json={"score": 3})

    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    entry = report["svg_gallery"][0]["entries"][0]
    assert entry["rating"] == 4.5 and entry["rating_count"] == 2 and entry["my_score"] == 5

    # 通道分是各张图平均分的平均：(4.5 + 3) / 2；没评过的通道排在最后
    drawn = (await admin_client.get("/api/text/leaderboard/drawings?suite_id=default")).json()
    by_key = {c["key"]: c for c in drawn["channels"]}
    ref = by_key[str(ids["ref"])]
    assert ref["rating"] == 3.75 and ref["rated"] == 2 and ref["reviews"] == 3
    assert by_key[str(ids["target"])]["rating"] is None
    assert drawn["by_rating"] == [str(ids["ref"]), str(ids["target"])]

    # 撤销评分
    undone = (
        await admin_client.put(
            f"/api/text/jobs/{ref_entries[1]['job_id']}/review", json={"score": None}
        )
    ).json()
    assert undone["rating"] is None and undone["rating_count"] == 0 and undone["my_score"] is None

    # 分数越界、没画出来的图、不是画图题的任务都不能评
    assert (
        await admin_client.put(f"/api/text/jobs/{job_id}/review", json={"score": 6})
    ).status_code == 422
    assert (
        await admin_client.put(f"/api/text/jobs/{job_id}/review", json={"score": 0})
    ).status_code == 422
    bad = await admin_client.put(
        f"/api/text/jobs/{target_entry['job_id']}/review", json={"score": 3}
    )
    assert bad.status_code == 422
    assert (
        await admin_client.put("/api/text/jobs/nope/review", json={"score": 3})
    ).status_code == 404
    job = await session.get(TextJob, job_id)
    job.category = "code"
    await session.commit()
    assert (
        await admin_client.put(f"/api/text/jobs/{job_id}/review", json={"score": 3})
    ).status_code == 404
