"""题库加载：格式校验、版本哈希、档位选题、私有题库发现。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import settings
from app.textbench import suite as suite_mod
from app.textbench.suite import SuiteError, get_suite, list_suites, load_suite, suite_version

META = """
name: 测试题库
tiers:
  quick:
    label: 快速
    categories:
      fingerprint: {count: 2, samples: 1}
  full:
    categories:
      fingerprint: {count: all, samples: 2}
"""

ITEMS = """
items:
  - {id: a, kind: tokenizer, prompt: "甲"}
  - {id: b, kind: tokenizer, prompt: "乙"}
  - {id: c, kind: cache, prompt: "丙", samples: 3}
"""


def make_suite(root: Path, meta: str = META, items: str = ITEMS) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "suite.yaml").write_text(meta, encoding="utf-8")
    (root / "fingerprint.yaml").write_text(items, encoding="utf-8")
    return root


def test_builtin_default_suite_loads():
    suite = get_suite("default")
    assert suite.builtin is True
    assert len(suite.version) == 12
    assert suite.item_count()["fingerprint"] >= 6
    kinds = {item.data["kind"] for item in suite.items["fingerprint"]}
    assert kinds == {"tokenizer", "reasoning", "cache"}
    assert {"quick", "full"} <= set(suite.tiers)


def test_tier_selection_and_sample_override(tmp_path):
    suite = load_suite(make_suite(tmp_path / "s"))
    quick = suite.select("quick")
    assert [(i.probe_id, n) for i, n in quick] == [("fingerprint/a", 1), ("fingerprint/b", 1)]
    full = suite.select("full")
    # 题目自带 samples 时优先
    assert [(i.probe_id, n) for i, n in full] == [
        ("fingerprint/a", 2),
        ("fingerprint/b", 2),
        ("fingerprint/c", 3),
    ]
    with pytest.raises(SuiteError, match="没有档位"):
        suite.select("nope")


def test_version_changes_with_content_and_ignores_line_endings(tmp_path):
    root = make_suite(tmp_path / "s")
    v1 = suite_version(root)
    (root / "fingerprint.yaml").write_bytes(ITEMS.replace("\n", "\r\n").encode())
    assert suite_version(root) == v1
    (root / "fingerprint.yaml").write_text(ITEMS.replace("甲", "丁"), encoding="utf-8")
    assert suite_version(root) != v1


def test_items_can_be_split_into_folder(tmp_path):
    root = make_suite(tmp_path / "s")
    (root / "fingerprint").mkdir()
    (root / "fingerprint" / "more.yaml").write_text(
        "items:\n  - {id: d, kind: tokenizer, prompt: 丁}\n", encoding="utf-8"
    )
    suite = load_suite(root)
    assert [i.probe_id for i in suite.items["fingerprint"]][-1] == "fingerprint/d"


@pytest.mark.parametrize(
    ("meta", "items", "message"),
    [
        ("name: x\n", ITEMS, "缺少 tiers"),
        (META, "items:\n  - {kind: tokenizer}\n", "缺少 id"),
        (META, "items:\n  - {id: a}\n  - {id: a}\n", "重复"),
        (META, "foo: 1\n", "缺少 items"),
        (META, "items: [\n", "不是合法的 YAML"),
        (
            "tiers:\n  quick:\n    categories:\n      magic: {count: 1}\n",
            ITEMS,
            "未知类别",
        ),
        (
            "tiers:\n  quick:\n    categories:\n      fingerprint: {count: 0}\n",
            ITEMS,
            "count",
        ),
    ],
)
def test_invalid_suites_explain_why(tmp_path, meta, items, message):
    root = make_suite(tmp_path / "s", meta, items)
    with pytest.raises(SuiteError, match=message):
        load_suite(root)


def test_private_suites_are_discovered_and_errors_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    make_suite(tmp_path / "suites" / "company")
    make_suite(tmp_path / "suites" / "broken", meta="name: 坏的\n")
    # 与内置题库重名的私有题库被忽略
    make_suite(tmp_path / "suites" / "default", meta=META.replace("测试题库", "冒名"))

    listed = {s["id"]: s for s in list_suites()}
    assert listed["company"]["builtin"] is False
    assert listed["company"]["items"] == {"fingerprint": 3}
    assert listed["company"]["tiers"][0]["calls_per_model"] == 2
    assert "error" in listed["broken"]
    # 有能用的私有题库时不列内置题库，但按 id 仍然可以用
    assert "default" not in listed
    assert get_suite("default").builtin is True
    assert get_suite("company").name == "测试题库"
    with pytest.raises(SuiteError, match="不存在"):
        get_suite("missing")
    assert suite_mod.private_dir() == tmp_path / "suites"


def test_builtin_suite_listed_without_usable_private_suite(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    assert [s["id"] for s in list_suites()] == ["default"]
    make_suite(tmp_path / "suites" / "broken", meta="name: 坏的\n")
    listed = {s["id"]: s for s in list_suites()}
    assert listed["default"]["builtin"] is True and "error" in listed["broken"]


def test_leaderboard_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    make_suite(tmp_path / "suites" / "main")
    make_suite(tmp_path / "suites" / "trial", meta=META + "leaderboard: false\n")
    listed = {s["id"]: s for s in list_suites()}
    # 标了 leaderboard: false 的题库照样能选来跑，只是不出现在榜单的下拉框里
    assert listed["main"]["leaderboard"] is True
    assert listed["trial"]["leaderboard"] is False
    assert get_suite("trial").tiers


def test_tier_contents_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    make_suite(tmp_path / "suites" / "main")
    tiers = {t["key"]: t for t in {s["id"]: s for s in list_suites()}["main"]["tiers"]}
    # 新建测评页靠 contents 写出每个档位包含哪些题、每题几次
    assert tiers["quick"]["contents"] == [
        {"category": "fingerprint", "items": 2, "samples": [1], "calls": 2}
    ]
    # 题目 c 自己写了 samples: 3，所以这一类的次数不止一种
    assert tiers["full"]["contents"] == [
        {"category": "fingerprint", "items": 3, "samples": [2, 3], "calls": 7}
    ]
    assert tiers["full"]["calls_per_model"] == 7
