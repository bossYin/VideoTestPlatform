"""SVG 绘图探针，即鹈鹕测试（docs/11 · 11.5 第 5 类）。

让模型用 SVG 画一幅图，报告里把各通道的图并排放在一起，直观看出能力差异。
只给人看，不计入能力分，也不参与真伪判定。

题目格式（svg.yaml）：
    - id: pelican-bicycle
      title: 鹈鹕骑自行车          # 报告里显示的题目名
      prompt: Generate an SVG of a pelican riding a bicycle
      max_tokens: 8192             # 可选

判分只做三件事：从回答里取出 <svg>，确认是合法的 XML，再做一遍清洗（去掉脚本、事件属性、
外部链接）。前端用 <img src="data:image/svg+xml,..."> 显示，img 里的 SVG 本来就不执行脚本、
不加载外部资源，清洗是第二道保险，也方便以后在别处使用这些图。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from ..adapters.base import ChatRequest, ChatResult
from ..suite import ProbeItem
from .base import ModelInfo, output_budget, simple_request

CATEGORY = "svg"
# 画图回答较长；不少接口的输出上限只有 8k，普通模型不再放宽
DEFAULT_MAX_TOKENS = 8192
# 思考模型画复杂动画时常先想两三万 token，32768 不够用（2026-12-18 章鱼弹钢琴有的通道全部用在思考上）
REASONING_MAX_TOKENS = 65536
SYSTEM = (
    "只输出一段完整的 SVG 代码，从 <svg 开始到 </svg> 结束，不要解释。"
    '画布固定为 viewBox="0 0 800 600"（4:3），画面铺满整个画布，不要留白边，不要写 width 和 height。'
    "需要动画时用 SVG 自带的动画元素（animate、animateTransform、animateMotion）或 <style> 里的 CSS 动画，"
    "不要用 JavaScript。"
)
# 单张图最多保留的字节数，超过的视为异常回答
MAX_SVG_BYTES = 300_000

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

_SVG_BLOCK = re.compile(r"<svg\b.*?</svg\s*>", re.IGNORECASE | re.DOTALL)
_SVG_OPEN = re.compile(r"<svg\b[^>]*>", re.IGNORECASE | re.DOTALL)
# 这些元素可能执行脚本或嵌入网页
_DROP_TAGS = {"script", "foreignobject", "iframe", "object", "embed", "handler", "listener"}
_SAFE_HREF = re.compile(r"^\s*(#|data:image/(png|jpeg|gif|webp);)", re.IGNORECASE)


def validate_item(item: ProbeItem) -> None:
    if not str(item.data.get("prompt") or "").strip():
        raise ValueError(f"SVG 题 {item.probe_id} 缺少 prompt")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def extract_svg(text: str) -> str | None:
    """回答里第一段完整的 <svg>…</svg>；只有开头没有结尾（输出被截断）时返回 None。"""
    match = _SVG_BLOCK.search(text or "")
    return match.group(0) if match else None


def _fix_namespaces(svg: str) -> str:
    """模型常漏写 xmlns；不补的话浏览器按 image/svg+xml 显示会失败。"""
    opening = _SVG_OPEN.match(svg)
    if not opening:
        return svg
    tag = opening.group(0)
    fixed = tag
    if not re.search(r"\sxmlns\s*=", tag):
        fixed = fixed.replace("<svg", f'<svg xmlns="{SVG_NS}"', 1)
    if "xlink:" in svg and not re.search(r"\sxmlns:xlink\s*=", tag):
        fixed = fixed.replace("<svg", f'<svg xmlns:xlink="{XLINK_NS}"', 1)
    return fixed + svg[len(tag) :]


def _clean(element: ET.Element) -> int:
    """就地删掉危险的子元素和属性，返回删掉的个数。"""
    removed = 0
    for child in list(element):
        if _local(child.tag) in _DROP_TAGS:
            element.remove(child)
            removed += 1
        else:
            removed += _clean(child)
    for name in list(element.attrib):
        local = _local(name)
        value = element.attrib[name]
        if local.startswith("on") or (local == "href" and not _SAFE_HREF.match(value)):
            del element.attrib[name]
            removed += 1
        elif "javascript:" in value.lower() or "url(http" in value.lower().replace(" ", ""):
            del element.attrib[name]
            removed += 1
    return removed


def sanitize(svg: str) -> tuple[str | None, dict[str, Any]]:
    """返回 (清洗后的 SVG, 说明)。不是合法 XML 时返回 None，说明里有 error。"""
    if len(svg.encode()) > MAX_SVG_BYTES:
        return None, {"error": "too_large"}
    # 不接受 DTD：既用不上，又能用实体做膨胀攻击
    if re.search(r"<!(DOCTYPE|ENTITY)", svg, re.IGNORECASE):
        return None, {"error": "doctype"}
    try:
        root = ET.fromstring(_fix_namespaces(svg))
    except ET.ParseError as exc:
        return None, {"error": "invalid_xml", "detail": str(exc)[:200]}
    if _local(root.tag) != "svg":
        return None, {"error": "not_svg"}
    removed = _clean(root)
    elements = sum(1 for _ in root.iter())
    cleaned = ET.tostring(root, encoding="unicode")
    return cleaned, {"elements": elements, "removed": removed, "animated": is_animated(root)}


class SvgProbe:
    category = CATEGORY

    def build(self, item: ProbeItem, model: ModelInfo) -> ChatRequest | None:
        req = simple_request(
            item,
            model,
            max_tokens=output_budget(
                model, item.data.get("max_tokens") or DEFAULT_MAX_TOKENS, REASONING_MAX_TOKENS
            ),
        )
        if not req.system:
            req.system = SYSTEM
        return req

    def grade(self, item: ProbeItem, result: ChatResult) -> tuple[float | None, dict[str, Any]]:
        raw = extract_svg(result.content)
        if raw is None:
            if result.finish_reason == "length" and not (result.content or "").strip():
                # 输出上限全用在思考上，正文一个字没写
                error = "reasoning_exhausted"
            elif _SVG_OPEN.search(result.content or ""):
                # 有开头没结尾，多半是输出到上限被截断
                error = "truncated"
            else:
                error = "no_svg"
            return None, {"valid": False, "error": error}
        cleaned, info = sanitize(raw)
        if cleaned is None:
            return None, {"valid": False, **info}
        return None, {"valid": True, "svg": cleaned, "bytes": len(cleaned.encode()), **info}


_ANIMATION_TAGS = {"animate", "animatetransform", "animatemotion", "set"}


def is_animated(root: ET.Element) -> bool:
    """清洗后的图里有没有动画：SVG 自带的动画元素，或 <style> 里的 CSS 动画。"""
    for el in root.iter():
        name = _local(el.tag)
        if name in _ANIMATION_TAGS:
            return True
        if name == "style" and re.search(r"@keyframes|animation\s*:", el.text or "", re.I):
            return True
        if re.search(r"animation\s*:", el.get("style") or "", re.I):
            return True
    return False


def gallery(items: list[ProbeItem], channels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """报告里的 SVG 画廊：每道题一组，组里是各通道的每次回答。

    channels 的每一项：{"key": 通道 ID, "jobs": [TextJob, ...]}（只含 svg 类别的任务）。
    """
    titles = {item.probe_id: item.data.get("title") or item.probe_id for item in items}
    prompts = {item.probe_id: str(item.data.get("prompt") or "") for item in items}
    probe_ids = [item.probe_id for item in items]
    for channel in channels:
        for job in channel["jobs"]:
            if job.probe_id not in titles:
                probe_ids.append(job.probe_id)
                titles[job.probe_id] = job.probe_id
                prompts[job.probe_id] = ""
    out = []
    for probe_id in probe_ids:
        entries = []
        for channel in channels:
            for job in sorted(channel["jobs"], key=lambda j: j.sample_idx):
                if job.probe_id != probe_id:
                    continue
                grade = job.grade_json or {}
                usage = job.usage_json or {}
                entries.append(
                    {
                        "channel": channel["key"],
                        "job_id": job.id,
                        "sample_idx": job.sample_idx,
                        "status": job.status,
                        "valid": grade.get("valid"),
                        "animated": grade.get("animated"),
                        "svg": grade.get("svg"),
                        "error": grade.get("error") or job.error_code,
                        "completion_tokens": usage.get("completion_tokens"),
                        "latency_ms": job.latency_ms,
                    }
                )
        if entries:
            out.append(
                {
                    "probe_id": probe_id,
                    "title": titles[probe_id],
                    "prompt": prompts[probe_id],
                    "entries": entries,
                }
            )
    return out
