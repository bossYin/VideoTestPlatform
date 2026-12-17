"""各类探针。新增类别：实现 Probe 协议并登记到 PROBES。"""

from __future__ import annotations

from .base import Probe
from .code import CodeProbe
from .fingerprint import FingerprintProbe

PROBES: dict[str, Probe] = {
    FingerprintProbe.category: FingerprintProbe(),
    CodeProbe.category: CodeProbe(),
}


def get_probe(category: str) -> Probe:
    probe = PROBES.get(category)
    if probe is None:
        raise ValueError(f"类别 {category} 的探针尚未实现")
    return probe


__all__ = ["PROBES", "Probe", "get_probe"]
