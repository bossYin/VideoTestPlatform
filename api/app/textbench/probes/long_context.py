"""长上下文探针（docs/11 · 11.5 第 4 类）：大海捞针，并检测输入被截断。

题目格式（suites/<题库>/long_context.yaml）：
    id          题目 ID
    length      输入长度（token 数，例如 32000），或 max（模型配置的上下文长度的 80%）
    position    针放在哪里：start / middle / end 只藏一条；all 一次藏四条（见下）
    type        和 position 相同即可；档位按 type 轮流抽题，快速档就能覆盖三个位置
    cap         只对 max 有效：最多测到多少 token（默认 200000，控制费用）

做法：
- 用固定的随机种子（题目 ID）生成一段英文运营日志当「草堆」，在指定位置放一句
  「北仓的门禁码是 NW-xxxx-XX」，另放一句南仓的门禁码做干扰，最后问北仓的门禁码。
- 草堆不存库：请求里只存一个占位符，worker 发送前按题目重新生成，内容每次都一样。
- 判分：回答里有正确的门禁码、并且没有干扰项的门禁码，才算做对。
- position 为 all 时，开头、中间、结尾各藏一个仓库的门禁码，再藏一个中途改过的（旧码在前、
  新码在后），每个仓库另有名字相近的干扰项。一次问齐四个，各占 25 分，一道题顶三道单处的题。

截断检测不看回答：同一个通道里，上游报告的 prompt_tokens 和目标长度的比值，
在长档位明显低于最短档位时，说明中转在转发前把输入截短了（docs/11 · 11.5）。
"""

from __future__ import annotations

import random
import re
import statistics
from dataclasses import dataclass
from typing import Any

from ..adapters.base import ChatRequest, ChatResult, Message
from ..suite import ProbeItem
from .base import ModelInfo, output_budget

CATEGORY = "long_context"
POSITIONS = ("start", "middle", "end")
# 一次考多处；报告里按 POSITIONS 加 updated（中途改过的那条）逐项显示
MANY = "all"
CHECKS = (*POSITIONS, "updated")
POSITION_AT = {"start": 0.05, "middle": 0.5, "end": 0.95}
# 估算用：生成的英文文本大约每 4 个字符一个 token（各家分词器略有差异，实际以上游报告为准）
CHARS_PER_TOKEN = 4.0
# max 档位按配置上下文长度的这个比例测，给提示词和分词差异留余量
MAX_RATIO = 0.8
DEFAULT_CAP = 200_000
# 固定长度超过配置上下文长度的这个比例就跳过
FIXED_LIMIT_RATIO = 0.9
# 没有配置上下文长度的模型按这个长度测
DEFAULT_WINDOW = 272_000
LONG_MAX_TOKENS = 2048
LONG_REASONING_MAX_TOKENS = 8192
# 长档位的 prompt_tokens / 目标长度，低于最短档位的这个比例就判为截断
TRUNCATION_RATIO = 0.7
MARKER = re.compile(r"\[\[VTP_HAYSTACK tokens=(\d+)\]\]")

PROMPT = (
    "Below is a long internal operations log. Read it carefully and answer the question "
    "at the end.\n\n<document>\n{haystack}\n</document>\n\n"
    "Question: What is the access code for the north warehouse? Reply with the code only."
)
NEEDLE = "Security note: the access code for the north warehouse is {code}."
DISTRACTOR = "Security note: the access code for the south warehouse is {code}."

MANY_PROMPT = (
    "Below is a long internal operations log. Read it carefully and answer the question "
    "at the end.\n\n<document>\n{haystack}\n</document>\n\n"
    "Question: What is the current access code for each of these four warehouses: "
    "north, harbor, west, east? Reply with exactly four lines, one per warehouse, "
    'in the form "north: WH-0000-XX", and nothing else.'
)
CODE_NOTE = "Security note: the access code for the {name} warehouse is {code}."
CHANGE_NOTE = "Security note: the access code for the {name} warehouse has been changed to {code}."

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_TEAMS = ("logistics", "billing", "platform", "support", "procurement", "quality", "facilities")
_OBJECTS = ("shipment", "invoice", "pallet", "ticket", "contract", "sensor", "forklift", "route")
_PLACES = ("east dock", "loading bay", "cold room", "main office", "parking area", "server room")
_VERBS = ("reviewed", "inspected", "updated", "archived", "rescheduled", "audited", "relabeled")
_NOTES = (
    "no further action was required",
    "the backlog is expected to clear by the end of the week",
    "two items were sent back for rework",
    "the supplier confirmed the revised schedule",
    "temperatures stayed within the normal range",
    "the night shift will follow up on the remaining work",
    "the checklist was signed off by the duty manager",
    "minor delays were caused by heavy traffic",
)


def length_label(length: Any) -> str:
    return "max" if length == "max" else f"{int(length) // 1000}k"


def validate_item(item: ProbeItem) -> None:
    data = item.data
    pid = item.probe_id
    length = data.get("length")
    if length != "max" and not (isinstance(length, int) and length >= 1000):
        raise ValueError(f"{pid} 的 length 应为不小于 1000 的整数或 max")
    if data.get("position") not in (*POSITIONS, MANY):
        raise ValueError(f"{pid} 的 position 应为 {' / '.join((*POSITIONS, MANY))}")
    cap = data.get("cap")
    if cap is not None and not (isinstance(cap, int) and cap >= 1000):
        raise ValueError(f"{pid} 的 cap 应为不小于 1000 的整数")


def codes_for(probe_id: str) -> tuple[str, str]:
    """题目的正确门禁码和干扰项，由题目 ID 决定。"""
    rng = random.Random(f"code:{probe_id}")
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"

    def one() -> str:
        return f"NW-{rng.randint(1000, 9999)}-{rng.choice(letters)}{rng.choice(letters)}"

    right = one()
    wrong = one()
    while wrong == right:
        wrong = one()
    return right, wrong


@dataclass(frozen=True)
class Needle:
    """藏在长文里的一条门禁码。old 是改之前的码；decoy 属于名字相近的另一个仓库，都是干扰。"""

    key: str
    name: str
    code: str
    at: float
    decoy_name: str
    decoy: str
    decoy_at: float
    old: str = ""
    changed_at: float = 0.0


def needles_for(probe_id: str) -> list[Needle]:
    """多处题的四条信息，由题目 ID 决定，每次评测内容相同。"""
    rng = random.Random(f"codes:{probe_id}")
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    used: set[str] = set()

    def one() -> str:
        while True:
            code = f"WH-{rng.randint(1000, 9999)}-{rng.choice(letters)}{rng.choice(letters)}"
            if code not in used:
                used.add(code)
                return code

    return [
        Needle("start", "north", one(), POSITION_AT["start"], "north annex", one(), 0.62),
        Needle("middle", "harbor", one(), POSITION_AT["middle"], "harbor overflow", one(), 0.2),
        Needle("end", "west", one(), POSITION_AT["end"], "west transit", one(), 0.4),
        Needle("updated", "east", one(), 0.3, "east annex", one(), 0.85, one(), 0.7),
    ]


def target_tokens(item: ProbeItem, model: ModelInfo) -> int | None:
    """这道题对这个模型测多长；返回 None 表示跳过。"""
    length = item.data["length"]
    window = model.context_window or DEFAULT_WINDOW
    if length == "max":
        return min(int(window * MAX_RATIO), int(item.data.get("cap") or DEFAULT_CAP))
    return None if length > window * FIXED_LIMIT_RATIO else int(length)


def _sentence(rng: random.Random) -> str:
    return (
        f"On {rng.choice(_DAYS)}, the {rng.choice(_TEAMS)} team {rng.choice(_VERBS)} "
        f"{rng.randint(2, 480)} {rng.choice(_OBJECTS)} records near the {rng.choice(_PLACES)}, "
        f"and {rng.choice(_NOTES)}."
    )


def haystack(probe_id: str, position: str, tokens: int) -> str:
    """生成草堆并埋针。同样的参数每次生成的内容完全一样。"""
    rng = random.Random(f"hay:{probe_id}")
    budget = int(tokens * CHARS_PER_TOKEN)
    sentences: list[str] = []
    size = 0
    while size < budget:
        sentence = _sentence(rng)
        sentences.append(sentence)
        size += len(sentence) + 1
    count = len(sentences)
    if position == MANY:
        inserts = []
        for n in needles_for(probe_id):
            first = CODE_NOTE.format(name=n.name, code=n.old or n.code)
            inserts.append((int(count * n.at), first))
            decoy = CODE_NOTE.format(name=n.decoy_name, code=n.decoy)
            inserts.append((int(count * n.decoy_at), decoy))
            if n.old:
                changed = CHANGE_NOTE.format(name=n.name, code=n.code)
                inserts.append((int(count * n.changed_at), changed))
    else:
        right, wrong = codes_for(probe_id)
        # 干扰项放在离针较远的地方
        distractor_at = int(count * (0.7 if position == "start" else 0.25))
        inserts = [
            (int(count * POSITION_AT[position]), NEEDLE.format(code=right)),
            (distractor_at, DISTRACTOR.format(code=wrong)),
        ]
    # 从后往前插，前面的下标不受影响
    for index, text in sorted(inserts, key=lambda pair: pair[0], reverse=True):
        sentences.insert(index, text)
    return " ".join(sentences)


def marker_tokens(text: str) -> int | None:
    match = MARKER.search(text or "")
    return int(match.group(1)) if match else None


def request_target(request_json: dict[str, Any] | None) -> int | None:
    """从存库的请求里取出目标长度（报告里用）。"""
    for message in (request_json or {}).get("messages") or []:
        found = marker_tokens(str(message.get("content") or ""))
        if found is not None:
            return found
    return None


def _normalize(text: str) -> str:
    """去掉空白和各种连字符、破折号，大写：NW-7041-JM、nw 7041 jm、NW–7041–JM 都算同一个码。"""
    return re.sub(r"[\s\-\u2010-\u2015\u2212_]+", "", (text or "").upper())


_ANSWER_TOKEN = re.compile(
    r"\b(?:north|harbor|west|east)\b"
    r"|WH[\s\-\u2010-\u2015\u2212_]*\d{4}[\s\-\u2010-\u2015\u2212_]*[A-Z]{2}\b",
    re.IGNORECASE,
)


def needle_answers(answer: str, needles: list[Needle]) -> dict[str, list[str]]:
    """每个仓库后面跟着的码；同一个仓库说了几遍时以最后一遍为准。
    没写仓库名、正好四个码时按提问顺序对应。"""
    names = [n.name for n in needles]
    out: dict[str, list[str]] = {}
    codes: list[str] = []
    name, fresh = "", False
    for token in _ANSWER_TOKEN.findall(answer or ""):
        if token.lower() in names:
            name, fresh = token.lower(), True
            continue
        code = _normalize(token)
        codes.append(code)
        if not name:
            continue
        if fresh:
            out[name], fresh = [], False
        if code not in out[name]:
            out[name].append(code)
    if not name and len(codes) == len(names):
        return {n: [c] for n, c in zip(names, codes, strict=True)}
    return out


def grade_needles(probe_id: str, answer: str) -> tuple[dict[str, bool], list[str]]:
    """逐条判对错：返回每条的结果，和没答对的说明。"""
    needles = needles_for(probe_id)
    given = needle_answers(answer, needles)
    known = {_normalize(c) for n in needles for c in (n.code, n.old, n.decoy) if c}
    checks: dict[str, bool] = {}
    problems: list[str] = []
    for n in needles:
        got = given.get(n.name) or []
        checks[n.key] = got == [_normalize(n.code)]
        if checks[n.key]:
            continue
        if not got:
            why = "没有给出答案"
        elif len(got) > 1:
            why = "给了不止一个码"
        elif n.old and got[0] == _normalize(n.old):
            why = "答成了改之前的旧码"
        elif got[0] in known:
            why = "答成了别的仓库的码"
        else:
            why = "答的码在文中不存在"
        problems.append(f"{n.name} 仓库：{why}，应为 {n.code}")
    return checks, problems


def _long_budget(item: ProbeItem, model: ModelInfo, tokens: int) -> int:
    """输入已经占了窗口的大头：思考模型只放宽到 8192，并且输入加输出不超过窗口。"""
    budget = output_budget(
        model, item.data.get("max_tokens") or LONG_MAX_TOKENS, LONG_REASONING_MAX_TOKENS
    )
    window = model.context_window or DEFAULT_WINDOW
    return min(budget, max(LONG_MAX_TOKENS, window - tokens - 1024))


class LongContextProbe:
    category = CATEGORY

    def build(self, item: ProbeItem, model: ModelInfo) -> ChatRequest | None:
        tokens = target_tokens(item, model)
        if tokens is None:
            return None
        placeholder = f"[[VTP_HAYSTACK tokens={tokens}]]"
        prompt = MANY_PROMPT if item.data["position"] == MANY else PROMPT
        return ChatRequest(
            model=model.upstream_model,
            messages=[Message("user", prompt.format(haystack=placeholder))],
            max_tokens=_long_budget(item, model, tokens),
            temperature=item.data.get("temperature"),
        )

    def prepare(self, item: ProbeItem, request: ChatRequest) -> ChatRequest:
        """发送前把占位符换成真正的长文本。"""
        for message in request.messages:
            match = MARKER.search(message.content)
            if match is not None:
                text = haystack(item.probe_id, item.data["position"], int(match.group(1)))
                message.content = message.content.replace(match.group(0), text, 1)
        return request

    def estimate_input_tokens(self, request: ChatRequest) -> int:
        """费用预估用：占位符按目标长度算。"""
        total = 0
        for message in request.messages:
            tokens = marker_tokens(message.content) or 0
            # 提示词的其余部分是英文，按每 4 个字符一个 token 估
            total += tokens + int(len(MARKER.sub("", message.content)) / CHARS_PER_TOKEN)
        return total

    def grade(self, item: ProbeItem, result: ChatResult) -> tuple[float | None, dict[str, Any]]:
        common = {
            "length": length_label(item.data["length"]),
            "position": item.data["position"],
            "answer": (result.content or "")[:300],
            "prompt_tokens": result.usage.prompt_tokens,
            "truncated": result.finish_reason == "length",
        }
        if item.data["position"] == MANY:
            checks, problems = grade_needles(item.probe_id, result.content)
            score = sum(checks.values()) / len(checks)
            return score, {**common, "found": not problems, "checks": checks, "problems": problems}
        right, wrong = codes_for(item.probe_id)
        answer = _normalize(result.content)
        found = _normalize(right) in answer
        distracted = _normalize(wrong) in answer
        score = 1.0 if found and not distracted else 0.0
        return score, {**common, "found": found, "distracted": distracted}


# ---------------- 报告汇总 ----------------


def _expand(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """多处题的一次作答拆成每个位置一行；失败原因只在第一行记一次。"""
    out: list[dict[str, Any]] = []
    for row in rows:
        if row["position"] != MANY:
            out.append(row)
            continue
        checks = row.get("checks") or {}
        for i, key in enumerate(CHECKS):
            score = row.get("score")
            if score is not None:
                score = 1.0 if checks.get(key) else 0.0
            one = {**row, "position": key, "score": score, "part": 1 / len(CHECKS)}
            if i:
                one["repeated"] = True
            out.append(one)
    return out


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """一个通道的长上下文汇总。

    rows 每项：probe_id、length（标签）、position、target（目标长度）、score（失败为 None，上游超时为 0）、
    prompt_tokens、error_code；多处题另有 checks（每条答对没有）。
    """
    rows = _expand(rows)
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        target = row.get("target")
        group = groups.setdefault(
            row["length"],
            {"length": row["length"], "targets": [], "tokens": [], "positions": {}, "errors": {}},
        )
        if target:
            group["targets"].append(target)
        bucket = group["positions"].setdefault(row["position"], [])
        code = row.get("error_code") or ("ERROR" if row.get("score") is None else None)
        if code and not row.get("repeated"):
            group["errors"][code] = group["errors"].get(code, 0) + 1
        if row.get("score") is None:
            continue
        bucket.append(row["score"])
        if row.get("prompt_tokens"):
            group["tokens"].append(row["prompt_tokens"])

    lengths = []
    for group in groups.values():
        target = int(statistics.median(group["targets"])) if group["targets"] else None
        tokens = int(statistics.median(group["tokens"])) if group["tokens"] else None
        positions = {
            pos: (round(sum(v) / len(v), 3) if v else None) for pos, v in group["positions"].items()
        }
        scored = [r for r in positions.values() if r is not None]
        lengths.append(
            {
                "length": group["length"],
                "target_tokens": target,
                "prompt_tokens": tokens,
                "ratio": round(tokens / target, 3) if tokens and target else None,
                "rate": round(sum(scored) / len(scored), 3) if scored else None,
                "positions": {p: positions[p] for p in CHECKS if p in positions},
                "errors": group["errors"],
            }
        )
    lengths.sort(key=lambda g: g["target_tokens"] or 0)

    per_item: dict[str, list[tuple[float, float]]] = {}
    for row in rows:
        if row.get("score") is not None:
            entry = (row["score"], row.get("part", 1.0))
            per_item.setdefault(row["probe_id"], []).append(entry)
    items = [
        {
            "probe_id": pid,
            "samples": round(sum(part for _, part in v)),
            "rate": round(sum(score for score, _ in v) / len(v), 3),
        }
        for pid, v in sorted(per_item.items())
    ]

    graded = [g for g in lengths if g["rate"] is not None]
    rates = [r for g in graded for r in g["positions"].values() if r is not None]
    return {
        "score": round(100 * sum(rates) / len(rates), 1) if rates else None,
        "lengths": lengths,
        "effective": _effective(lengths),
        "truncation": detect_truncation(lengths),
        "items": items,
        "max_prompt_tokens": max((g["prompt_tokens"] or 0 for g in lengths), default=0) or None,
    }


def _effective(lengths: list[dict[str, Any]]) -> dict[str, Any] | None:
    """有效上下文长度：从最短档位往上，每个位置都过半数找到、且没有调用失败的最大档位。
    中途改过的那条不看：答成旧码是没读仔细，不代表这个长度读不到。"""
    best = None
    for group in lengths:
        rates = [r for pos, r in group["positions"].items() if pos != "updated"]
        ok = rates and all(r is not None and r >= 0.5 for r in rates) and not group["errors"]
        if not ok:
            break
        best = {"length": group["length"], "tokens": group["target_tokens"]}
    return best


def detect_truncation(lengths: list[dict[str, Any]]) -> dict[str, Any] | None:
    """最短档位的 prompt_tokens / 目标长度作为这个通道的基准比值（分词器差异就抵消了），
    更长的档位比值明显变小，说明输入在转发前被截短。"""
    measured = [g for g in lengths if g["ratio"]]
    if len(measured) < 2:
        return None
    base = measured[0]
    for group in measured[1:]:
        if group["ratio"] < base["ratio"] * TRUNCATION_RATIO:
            return {
                "length": group["length"],
                "target_tokens": group["target_tokens"],
                "prompt_tokens": group["prompt_tokens"],
                "expected_tokens": int(group["target_tokens"] * base["ratio"]),
                "base_length": base["length"],
            }
    return None
