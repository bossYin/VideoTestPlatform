"""各类探针。新增类别：实现 Probe 协议并登记到 PROBES。"""

from __future__ import annotations

from . import code, contest, long_context, svg, tools
from .base import Probe
from .code import CodeProbe
from .contest import ContestProbe
from .fingerprint import FingerprintProbe
from .long_context import LongContextProbe
from .svg import SvgProbe
from .tools import ToolsProbe

PROBES: dict[str, Probe] = {
    FingerprintProbe.category: FingerprintProbe(),
    CodeProbe.category: CodeProbe(),
    ContestProbe.category: ContestProbe(),
    ToolsProbe.category: ToolsProbe(),
    LongContextProbe.category: LongContextProbe(),
    SvgProbe.category: SvgProbe(),
}


# 加载题库时的格式检查
VALIDATORS = {
    "code": code.validate_item,
    "contest": contest.validate_item,
    "tools": tools.validate_item,
    "long_context": long_context.validate_item,
    "svg": svg.validate_item,
}


def get_probe(category: str) -> Probe:
    probe = PROBES.get(category)
    if probe is None:
        raise ValueError(f"类别 {category} 的探针尚未实现")
    return probe


__all__ = ["PROBES", "VALIDATORS", "Probe", "get_probe"]
