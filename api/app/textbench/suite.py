"""题库加载（docs/11 · 11.8）。

题库是一个目录：
    suite.yaml            名称、说明、档位定义（每类抽几道题、每道采样几次）
    <类别>.yaml           该类别的题目列表 items: [...]
    <类别>/*.yaml         题目较多时按文件拆分，每个文件同样是 items: [...]

随代码入库的公开题库放在 app/textbench/suites/，私有题库放在 DATA_DIR/suites/（不入库）。
题库版本 = 目录内所有文件内容的哈希，改了任何一道题版本号就变，旧基线自动失效。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..core.config import settings

BUILTIN_DIR = Path(__file__).parent / "suites"
CATEGORIES = ("fingerprint", "code", "contest", "tools", "long_context", "svg")
VERSION_LENGTH = 12
# 出题校准用的内置档位：每题 1 次（docs/11 · 11.8）。完整档的代码题按标签选题时，
# 校准只跑完整档那些题；否则跑全部代码题。
CALIBRATE_TIER = "calibrate"
CALIBRATE_SAMPLES = 1
# 内置的「绘图」档位：只画 SVG（鹈鹕测试），每题画一张，几分钟出图，不算能力分、不进榜单排名
DRAW_TIER = "draw"
DRAW_SAMPLES = 1
# 手动挑题：不按档位选，建批次时直接给题目 ID。成绩只在报告里看，不进榜单
PICK_TIER = "picked"
# 计入能力分的类别；只有这些题变了才算改题
SCORED_CATEGORIES = ("code", "contest", "tools", "long_context")


class SuiteError(ValueError):
    """题库格式错误；消息直接展示给管理员。"""


@dataclass(frozen=True)
class ProbeItem:
    probe_id: str
    category: str
    data: dict[str, Any]

    @property
    def samples(self) -> int | None:
        value = self.data.get("samples")
        return int(value) if value is not None else None


@dataclass(frozen=True)
class CategoryPlan:
    # None 表示全部题目
    count: int | None
    samples: int
    # 只从带这些标签之一的题目里选；None 表示不限
    tags: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Tier:
    key: str
    label: str
    categories: dict[str, CategoryPlan]


@dataclass
class Suite:
    id: str
    name: str
    description: str
    version: str
    builtin: bool
    tiers: dict[str, Tier]
    items: dict[str, list[ProbeItem]] = field(default_factory=dict)
    # 是否出现在榜单的题库下拉框里；suite.yaml 写 leaderboard: false 的题库（试跑、校准用）只在新建测评里能选
    leaderboard: bool = True

    def item_count(self) -> dict[str, int]:
        return {category: len(items) for category, items in self.items.items()}

    def all_tiers(self) -> dict[str, Tier]:
        """题库定义的档位，再加上内置的「绘图」「校准」档位（题库没有自己定义时）。"""
        tiers = dict(self.tiers)
        if DRAW_TIER not in tiers and self.items.get("svg"):
            tiers[DRAW_TIER] = Tier(
                key=DRAW_TIER,
                label="绘图",
                categories={"svg": CategoryPlan(count=None, samples=DRAW_SAMPLES)},
            )
        if CALIBRATE_TIER not in tiers and self.items.get("code"):
            tiers[CALIBRATE_TIER] = Tier(
                key=CALIBRATE_TIER,
                label="校准",
                categories={
                    "code": CategoryPlan(
                        count=None, samples=CALIBRATE_SAMPLES, tags=self._full_code_tags()
                    )
                },
            )
        return tiers

    def _full_code_tags(self) -> tuple[str, ...] | None:
        """完整档的代码题标签；没有完整档或没写标签时返回 None（即全部代码题）。"""
        full = self.tiers.get("full")
        plan = full.categories.get("code") if full else None
        return plan.tags if plan else None

    def scored_hash(self) -> str:
        """计分题和完整档的内容标识。只改指纹题、画图题、说明或题目顺序时不变，趋势图据此判断有没有改题。"""
        full = self.tiers.get("full")
        plans = {c: str(full.categories.get(c)) if full else "" for c in SCORED_CATEGORIES}
        parts = sorted(_content(i) for c in SCORED_CATEGORIES for i in self.items.get(c, []))
        raw = json.dumps([plans, parts], sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode()).hexdigest()[:VERSION_LENGTH]

    def default_samples(self, item: ProbeItem) -> int:
        """单独挑一道题时跑几次：题目自己写的优先，其次按完整档。"""
        full = self.tiers.get("full")
        plan = full.categories.get(item.category) if full else None
        return item.samples or (plan.samples if plan else 1)

    def pick(self, probe_ids: list[str]) -> list[tuple[ProbeItem, int]]:
        """按题目 ID 挑题，保持题库里的顺序。"""
        wanted = set(probe_ids)
        chosen = [
            (item, self.default_samples(item))
            for category in CATEGORIES
            for item in self.items.get(category, [])
            if item.probe_id in wanted
        ]
        missing = wanted - {item.probe_id for item, _ in chosen}
        if missing:
            raise SuiteError(f"题库「{self.name}」里没有这些题：{'、'.join(sorted(missing))}")
        return chosen

    def select(self, tier_key: str) -> list[tuple[ProbeItem, int]]:
        """按档位选题：返回 (题目, 采样次数)。题目自己写了 samples 时以题目为准（校准档除外）。"""
        tier = self.all_tiers().get(tier_key)
        if tier is None:
            raise SuiteError(f"题库「{self.name}」没有档位 {tier_key}")
        chosen: list[tuple[ProbeItem, int]] = []
        for category in CATEGORIES:
            plan = tier.categories.get(category)
            items = self.items.get(category) or []
            if plan is None or not items:
                continue
            if plan.tags is not None:
                items = [i for i in items if set(_tags(i)) & set(plan.tags)]
            picked = items if plan.count is None else _spread(items, plan.count)
            if tier_key == CALIBRATE_TIER:
                chosen.extend((item, plan.samples) for item in picked)
            else:
                chosen.extend((item, item.samples or plan.samples) for item in picked)
        return chosen


def _content(item: ProbeItem) -> str:
    """影响得分的内容；标题、难度、标签和参考答案不算。"""
    ignored = {"title", "difficulty", "tags", "solution", "note"}
    data = {k: v for k, v in item.data.items() if k not in ignored}
    return json.dumps([item.probe_id, data], sort_keys=True, ensure_ascii=False, default=str)


def _tags(item: ProbeItem) -> list[str]:
    raw = item.data.get("tags") or []
    return [str(t) for t in raw] if isinstance(raw, list) else [str(raw)]


def _spread(items: list[ProbeItem], count: int) -> list[ProbeItem]:
    """抽一部分题时按题型轮流取，保证快速档也覆盖各种题型；同一题型内保持文件里的顺序。"""
    groups: dict[Any, list[ProbeItem]] = {}
    for item in items:
        groups.setdefault(item.data.get("type"), []).append(item)
    picked: list[ProbeItem] = []
    queues = list(groups.values())
    while len(picked) < count and any(queues):
        for queue in queues:
            if queue and len(picked) < count:
                picked.append(queue.pop(0))
    order = {id(item): i for i, item in enumerate(items)}
    return sorted(picked, key=lambda item: order[id(item)])


def suite_version(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        if path.suffix not in (".yaml", ".yml", ".py", ".txt", ".md"):
            continue
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        # 统一换行，避免 Windows 检出（CRLF）和 Linux 算出不同的版本
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
        digest.update(b"\0")
    return digest.hexdigest()[:VERSION_LENGTH]


def _read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SuiteError(f"{path.name} 不是合法的 YAML：{exc}") from exc


def _parse_plan(category: str, raw: Any, where: str) -> CategoryPlan:
    if not isinstance(raw, dict):
        raise SuiteError(f"{where}.{category} 应为 {{count, samples}}")
    count = raw.get("count", "all")
    if count != "all" and (not isinstance(count, int) or count < 1):
        raise SuiteError(f"{where}.{category}.count 应为正整数或 all")
    samples = raw.get("samples", 1)
    if not isinstance(samples, int) or samples < 1:
        raise SuiteError(f"{where}.{category}.samples 应为正整数")
    tags = raw.get("tags")
    if tags is not None:
        if isinstance(tags, str):
            tags = [tags]
        if not isinstance(tags, list) or not tags or not all(isinstance(t, str) for t in tags):
            raise SuiteError(f"{where}.{category}.tags 应为非空的字符串列表")
        tags = tuple(tags)
    return CategoryPlan(count=None if count == "all" else count, samples=samples, tags=tags)


def _parse_tiers(raw: Any) -> dict[str, Tier]:
    if not isinstance(raw, dict) or not raw:
        raise SuiteError("suite.yaml 缺少 tiers")
    tiers: dict[str, Tier] = {}
    for key, spec in raw.items():
        if not isinstance(spec, dict):
            raise SuiteError(f"tiers.{key} 格式错误")
        categories = spec.get("categories") or {}
        unknown = set(categories) - set(CATEGORIES)
        if unknown:
            raise SuiteError(f"tiers.{key} 有未知类别：{', '.join(sorted(unknown))}")
        tiers[str(key)] = Tier(
            key=str(key),
            label=str(spec.get("label") or key),
            categories={
                c: _parse_plan(c, v, f"tiers.{key}.categories") for c, v in categories.items()
            },
        )
    return tiers


def _parse_items(category: str, path: Path, seen: set[str]) -> list[ProbeItem]:
    data = _read_yaml(path)
    raw_items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(raw_items, list):
        raise SuiteError(f"{path.name} 缺少 items 列表")
    items: list[ProbeItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict) or not str(raw.get("id") or "").strip():
            raise SuiteError(f"{path.name} 里有题目缺少 id")
        probe_id = f"{category}/{str(raw['id']).strip()}"
        if probe_id in seen:
            raise SuiteError(f"题目 ID 重复：{probe_id}")
        seen.add(probe_id)
        item = ProbeItem(probe_id=probe_id, category=category, data=dict(raw))
        _validate(item, path)
        items.append(item)
    return items


def _validate(item: ProbeItem, path: Path) -> None:
    """各类别自己的格式检查；放在加载时做，题库写错了在设置页就能看到原因。"""
    from .probes import VALIDATORS

    validate = VALIDATORS.get(item.category)
    if validate is None:
        return
    try:
        validate(item)
    except ValueError as exc:
        raise SuiteError(f"{path.name}：{exc}") from exc


def load_suite(root: Path, *, builtin: bool = False) -> Suite:
    meta_path = root / "suite.yaml"
    if not meta_path.is_file():
        raise SuiteError(f"{root.name} 缺少 suite.yaml")
    meta = _read_yaml(meta_path) or {}
    if not isinstance(meta, dict):
        raise SuiteError("suite.yaml 格式错误")

    items: dict[str, list[ProbeItem]] = {}
    seen: set[str] = set()
    for category in CATEGORIES:
        files: list[Path] = []
        single = root / f"{category}.yaml"
        if single.is_file():
            files.append(single)
        folder = root / category
        if folder.is_dir():
            files.extend(sorted(folder.glob("*.yaml")))
        for path in files:
            items.setdefault(category, []).extend(_parse_items(category, path, seen))

    return Suite(
        id=root.name,
        name=str(meta.get("name") or root.name),
        description=str(meta.get("description") or ""),
        version=suite_version(root),
        builtin=builtin,
        tiers=_parse_tiers(meta.get("tiers")),
        items=items,
        leaderboard=meta.get("leaderboard", True) is not False,
    )


def private_dir() -> Path:
    return Path(settings.data_dir) / "suites"


def discover() -> dict[str, tuple[Path, bool]]:
    """可用题库：{id: (目录, 是否内置)}。私有题库与内置题库重名时以内置为准。"""
    found: dict[str, tuple[Path, bool]] = {}
    for base, builtin in ((BUILTIN_DIR, True), (private_dir(), False)):
        if not base.is_dir():
            continue
        for root in sorted(base.iterdir()):
            if (root / "suite.yaml").is_file() and root.name not in found:
                found[root.name] = (root, builtin)
    return found


def get_suite(suite_id: str) -> Suite:
    entry = discover().get(suite_id)
    if entry is None:
        raise SuiteError(f"题库 {suite_id} 不存在")
    root, builtin = entry
    return load_suite(root, builtin=builtin)


def list_suites() -> list[dict[str, Any]]:
    """设置页、新建测评和榜单用的题库列表；格式错误的题库也列出来并给出原因。

    有能用的私有题库时不列内置题库：内置题库是给没有私有题库的部署和自动测试用的示例，
    和正式题库放在一起容易选错。按 id 直接用内置题库（接口、测试）不受影响。
    """
    result: list[dict[str, Any]] = []
    for suite_id, (root, builtin) in discover().items():
        try:
            suite = load_suite(root, builtin=builtin)
        except SuiteError as exc:
            result.append({"id": suite_id, "builtin": builtin, "error": str(exc)})
            continue
        result.append(
            {
                "id": suite.id,
                "name": suite.name,
                "description": suite.description,
                "version": suite.version,
                "builtin": suite.builtin,
                "leaderboard": suite.leaderboard,
                "items": suite.item_count(),
                "tiers": [_tier_info(suite, t.key, t.label) for t in suite.all_tiers().values()],
            }
        )
    if any(not s["builtin"] and "error" not in s for s in result):
        result = [s for s in result if not s["builtin"]]
    return result


def list_probes(suite_id: str) -> list[dict[str, Any]]:
    """挑题用的题目列表，不含题面、测试和答案。"""
    suite = get_suite(suite_id)
    quick = {i.probe_id for i, _ in suite.select("quick")} if "quick" in suite.tiers else set()
    full = {i.probe_id for i, _ in suite.select("full")} if "full" in suite.tiers else set()
    return [
        {
            "probe_id": item.probe_id,
            "category": category,
            "title": str(item.data.get("title") or ""),
            "type": item.data.get("type") or item.data.get("kind"),
            "difficulty": item.data.get("difficulty"),
            "samples": suite.default_samples(item),
            "quick": item.probe_id in quick,
            "full": item.probe_id in full,
        }
        for category in CATEGORIES
        for item in suite.items.get(category, [])
    ]


def _tier_info(suite: Suite, key: str, label: str) -> dict[str, Any]:
    """档位的摘要：每个模型的调用次数，以及每类题选了几道、每题跑几次（新建测评页的说明用）。"""
    chosen = suite.select(key)
    contents: list[dict[str, Any]] = []
    for category in CATEGORIES:
        picked = [n for item, n in chosen if item.category == category]
        if picked:
            contents.append(
                {
                    "category": category,
                    "items": len(picked),
                    "samples": sorted(set(picked)),
                    "calls": sum(picked),
                }
            )
    return {
        "key": key,
        "label": label,
        "calls_per_model": sum(n for _, n in chosen),
        "contents": contents,
    }
