"""批次导出 Excel：一张「批次信息」，一张「任务明细」。不含金额，只给计费方式。"""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.orm import Asset, Batch, Inspection, Job, Provider, ProviderModel, Review, User

CN_TZ = timezone(timedelta(hours=8))

STATUS = {
    "pending": "排队中",
    "queued": "已入队",
    "submitted": "已提交",
    "running": "生成中",
    "downloading": "下载中",
    "succeeded": "已完成",
    "failed": "失败",
    "timeout": "超时",
    "cancelled": "已取消",
}
VERDICT = {"green": "绿", "yellow": "黄", "red": "红"}
BILLING = {"run": "按条计费", "second": "按秒计费", "token": "按 token 计费"}
ROLE = {
    "first_frame": "首帧",
    "last_frame": "尾帧",
    "reference_image": "参考图",
    "reference_video": "参考视频",
}
DIMS = [
    ("quality", "画面质量"),
    ("motion", "动作自然"),
    ("consistency", "主体一致"),
    ("usable", "可用性"),
]
SKIPPED = re.compile(r"跳过|仅记录|不足|未配置")

FILL = {
    "green": PatternFill("solid", fgColor="D1FAE5"),
    "yellow": PatternFill("solid", fgColor="FEF3C7"),
    "red": PatternFill("solid", fgColor="FEE2E2"),
}
HEADER_FILL = PatternFill("solid", fgColor="E5E7EB")


def _time(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _refs_text(refs: list[dict[str, Any]] | None) -> str:
    counts = {"image": 0, "video": 0}
    parts = []
    for ref in refs or []:
        kind = ref.get("kind", "image")
        counts[kind] = counts.get(kind, 0) + 1
        label = ("视频" if kind == "video" else "图片") + str(counts[kind])
        parts.append(
            f"{label}·{ROLE.get(ref.get('role', ''), ref.get('role', ''))}·{ref.get('name') or ''}"
        )
    return "\n".join(parts)


def _checks_text(checks: list[dict[str, Any]], want: str) -> str:
    lines = []
    for c in checks:
        skipped = c.get("level") == "pass" and SKIPPED.search(c.get("detail") or "")
        if want == "skipped" and skipped:
            lines.append(c.get("title", ""))
        elif want in ("fail", "warn") and c.get("level") == want:
            lines.append(f"{c.get('title')}：{c.get('detail')}")
    return ("、" if want == "skipped" else "\n").join(lines)


async def build_batch_xlsx(session: AsyncSession, batch: Batch) -> bytes:
    rows = (
        await session.execute(
            select(
                Job,
                Provider.name,
                ProviderModel.alias,
                ProviderModel.upstream_model,
                ProviderModel.price_unit,
            )
            .join(Provider, Job.provider_id == Provider.id)
            .join(ProviderModel, Job.provider_model_id == ProviderModel.id)
            .where(Job.batch_id == batch.id)
            .order_by(Job.idx)
        )
    ).all()
    job_ids = [r[0].id for r in rows]
    videos: dict[str, Asset] = {}
    inspections: dict[str, Inspection] = {}
    reviews: dict[str, list[tuple[Review, str]]] = {}
    if job_ids:
        for asset in (
            await session.scalars(
                select(Asset).where(Asset.job_id.in_(job_ids), Asset.kind == "video")
            )
        ).all():
            videos[asset.job_id] = asset
        for ins in (
            await session.scalars(select(Inspection).where(Inspection.job_id.in_(job_ids)))
        ).all():
            inspections[ins.job_id] = ins
        for review, name in (
            await session.execute(
                select(Review, User.username)
                .join(User, Review.user_id == User.id)
                .where(Review.job_id.in_(job_ids))
            )
        ).all():
            reviews.setdefault(review.job_id, []).append((review, name))

    creator = await session.get(User, batch.created_by)
    wb = Workbook()

    # ---------- 批次信息 ----------
    info = wb.active
    info.title = "批次信息"
    first = rows[0][0] if rows else None
    counts: dict[str, int] = {}
    for job, *_ in rows:
        counts[job.status] = counts.get(job.status, 0) + 1
    info_rows = [
        ("批次", batch.name),
        ("批次 ID", batch.id),
        ("创建人", creator.username if creator else ""),
        ("创建时间", _time(batch.created_at)),
        ("导出时间", _time(datetime.now(UTC))),
        ("任务总数", len(rows)),
        ("状态分布", "，".join(f"{STATUS.get(k, k)} {v}" for k, v in counts.items())),
        ("提示词", first.prompt if first else ""),
        ("参考素材", _refs_text(first.refs_json) if first else ""),
        (
            "说明",
            "检测结论由机器给出，只判断规格与复用等硬指标；「未检测」项因样本不足或未配置而跳过，不代表通过。",
        ),
    ]
    for r in info_rows:
        info.append(list(r))
    for cell in info["A"]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="top")
    for cell in info["B"]:
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    info.column_dimensions["A"].width = 12
    info.column_dimensions["B"].width = 90

    # ---------- 任务明细 ----------
    ws = wb.create_sheet("任务明细")
    headers = [
        "序号",
        "平台",
        "模型",
        "上游模型",
        "状态",
        "失败原因",
        "比例",
        "请求时长(s)",
        "请求分辨率",
        "种子",
        "参考素材",
        "生成耗时(s)",
        "计费方式",
        "实际宽高",
        "实际时长(s)",
        "帧率",
        "码率(Mbps)",
        "编码器",
        "文件大小(MB)",
        "检测结论",
        "检测分数",
        "异常项",
        "需留意项",
        "未检测项",
        *[label for _, label in DIMS],
        "评分人",
        "备注",
        "提交时间",
        "完成时间",
        "任务 ID",
        "SHA256",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for n, (job, provider, alias, upstream, unit) in enumerate(rows, start=1):
        asset = videos.get(job.id)
        ins = inspections.get(job.id)
        checks = (ins.checks_json if ins else None) or []
        revs = reviews.get(job.id, [])
        dim_avgs = []
        for key, _label in DIMS:
            vals = [
                r.dims_json.get(key)
                for r, _ in revs
                if isinstance(r.dims_json, dict) and r.dims_json.get(key) is not None
            ]
            dim_avgs.append(round(sum(vals) / len(vals), 1) if vals else None)
        comments = "\n".join(f"{name}：{r.comment}" for r, name in revs if r.comment)
        error = " ".join(x for x in (job.error_code, job.error_msg) if x)
        ws.append(
            [
                n,
                provider,
                alias,
                upstream,
                STATUS.get(job.status, job.status),
                error,
                job.ratio,
                job.duration,
                job.resolution or "",
                job.seed,
                _refs_text(job.refs_json),
                round(job.latency_ms / 1000, 1) if job.latency_ms else None,
                BILLING.get(unit, unit),
                f"{asset.width}x{asset.height}" if asset and asset.width else "",
                round(asset.duration_ms / 1000, 2) if asset and asset.duration_ms else None,
                asset.fps if asset else None,
                round(asset.bit_rate / 1_000_000, 2) if asset and asset.bit_rate else None,
                asset.codec if asset else "",
                round(asset.bytes / 1024 / 1024, 2) if asset and asset.bytes else None,
                VERDICT.get(ins.verdict, ins.verdict) if ins else "",
                ins.score if ins else None,
                _checks_text(checks, "fail"),
                _checks_text(checks, "warn"),
                _checks_text(checks, "skipped"),
                *dim_avgs,
                "、".join(name for _, name in revs),
                comments,
                _time(job.submitted_at),
                _time(job.finished_at),
                job.id,
                asset.sha256 if asset else "",
            ]
        )
        if ins and ins.verdict in FILL:
            ws.cell(row=n + 1, column=headers.index("检测结论") + 1).fill = FILL[ins.verdict]

    widths = {
        "平台": 14,
        "模型": 26,
        "上游模型": 34,
        "失败原因": 30,
        "参考素材": 30,
        "异常项": 36,
        "需留意项": 36,
        "未检测项": 24,
        "备注": 30,
        "提交时间": 19,
        "完成时间": 19,
        "任务 ID": 24,
        "SHA256": 20,
    }
    for i, h in enumerate(headers, start=1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(h, 11)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    wb.active = 1

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
