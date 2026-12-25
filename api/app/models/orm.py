from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    role: Mapped[str] = mapped_column(String(16), default="member")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Provider(Base):
    __tablename__ = "providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    protocol: Mapped[str] = mapped_column(String(32), index=True)
    base_url: Mapped[str] = mapped_column(String(255))
    api_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    concurrency: Mapped[int] = mapped_column(Integer, default=3)
    timeout_s: Mapped[int] = mapped_column(Integer, default=1000)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    models: Mapped[list[ProviderModel]] = relationship(
        back_populates="provider", cascade="all, delete-orphan", lazy="selectin"
    )


class ProviderModel(Base):
    __tablename__ = "provider_models"
    __table_args__ = (UniqueConstraint("provider_id", "alias", name="uq_provider_model_alias"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("providers.id", ondelete="CASCADE"), index=True
    )
    alias: Mapped[str] = mapped_column(String(64))
    upstream_model: Mapped[str] = mapped_column(String(128))
    # 跨平台对比用的标准模型名，例如 seedance-2.0-fast；同名即视为同一个模型
    canonical_model: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    price_per_run: Mapped[float] = mapped_column(default=0.0)
    price_unit: Mapped[str] = mapped_column(String(16), default="run")
    ratios_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    durations_json: Mapped[list[int]] = mapped_column(JSON, default=list)
    resolutions_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    param_style: Mapped[str] = mapped_column(String(16), default="body")
    # 模型输入方式：any / text / image / reference
    input_mode: Mapped[str] = mapped_column(String(16), default="any")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    # 模态：video 视频生成 / text 文本模型，由所属平台的协议决定
    modality: Mapped[str] = mapped_column(String(8), default="video", index=True)
    # 文本模型：是否作为该标准模型的参照通道，以及参照等级（A 官方 / B 可信云厂商）
    is_reference: Mapped[bool] = mapped_column(Boolean, default=False)
    reference_tier: Mapped[str | None] = mapped_column(String(1), nullable=True)
    # 文本模型能力与单价（每百万 token）
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supports_tools: Mapped[bool] = mapped_column(Boolean, default=True)
    supports_reasoning: Mapped[bool] = mapped_column(Boolean, default=False)
    # 思考强度（none 到 max，空为沿用上游默认）和思考预算（token，主要给 Anthropic 协议）
    reasoning_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reasoning_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_input: Mapped[float] = mapped_column(default=0.0)
    price_output: Mapped[float] = mapped_column(default=0.0)

    provider: Mapped[Provider] = relationship(back_populates="models")


class Prompt(Base):
    __tablename__ = "prompts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(128))
    body: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tags_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    # 参考素材，格式同 jobs.refs_json；默认规格在工作台选用时带出来，空为不限
    refs_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    ratio: Mapped[str | None] = mapped_column(String(16), nullable=True)
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Batch(Base):
    __tablename__ = "batches"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), default="running")
    # 模态：video / text
    modality: Mapped[str] = mapped_column(String(8), default="video", index=True)
    # 文本测评：题库、题库内容哈希、档位
    suite_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    suite_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    tier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    total_jobs: Mapped[int] = mapped_column(Integer, default=0)
    stats_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index(
            "ux_jobs_dedup",
            "batch_id",
            "provider_id",
            "provider_model_id",
            "prompt_hash",
            "ratio",
            "duration",
            "resolution",
            "idx",
            unique=True,
        ),
        Index("ix_jobs_status_created", "status", "created_at"),
        Index("ix_jobs_prompt_hash", "prompt_hash"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), index=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id"))
    provider_model_id: Mapped[int] = mapped_column(ForeignKey("provider_models.id"))
    prompt: Mapped[str] = mapped_column(Text)
    prompt_hash: Mapped[str] = mapped_column(String(64))
    ratio: Mapped[str] = mapped_column(String(16))
    duration: Mapped[int] = mapped_column(Integer)
    resolution: Mapped[str] = mapped_column(String(16), default="")
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 参考素材：[{kind, role, ref_id | url}]
    refs_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    idx: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    provider_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    # 创建任务的幂等键：自动重试复用，手动重试清空重新生成
    idem_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_msg: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 上游报告生成完成的时间（不含下载与检测），latency_ms = generated_at - submitted_at
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost: Mapped[float | None] = mapped_column(nullable=True)
    raw_request_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    raw_response_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class TextJob(Base):
    """文本测评任务：一次模型调用一行（docs/11 · 11.7）。"""

    __tablename__ = "text_jobs"
    __table_args__ = (
        Index("ix_text_jobs_status_created", "status", "created_at"),
        Index("ix_text_jobs_batch_model", "batch_id", "provider_model_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), index=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id"))
    provider_model_id: Mapped[int] = mapped_column(ForeignKey("provider_models.id"))
    # 是否为本批次的参照通道（建批次时自动带上）
    is_reference: Mapped[bool] = mapped_column(Boolean, default=False)
    probe_id: Mapped[str] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(16))
    sample_idx: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    request_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    tool_calls_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    usage_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    finish_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    upstream_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 0 或 1；指纹、SVG 等不逐题判对错的为空
    score: Mapped[float | None] = mapped_column(nullable=True)
    grade_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_msg: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TextScore(Base):
    """榜单成绩：每个「批次 × 通道」一行，批次结束时计算（docs/11 · 11.7）。

    原厂基准就是 is_reference 为真的一条成绩；榜单按题库版本查这张表。
    """

    __tablename__ = "text_scores"
    __table_args__ = (
        UniqueConstraint("batch_id", "provider_model_id", name="uq_text_scores_batch_model"),
        Index("ix_text_scores_suite", "suite_id", "suite_version", "tier"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), index=True)
    provider_model_id: Mapped[int] = mapped_column(ForeignKey("provider_models.id"), index=True)
    # 冗余存一份，方便按模型分组
    canonical_model: Mapped[str] = mapped_column(String(128))
    suite_id: Mapped[str] = mapped_column(String(64))
    suite_version: Mapped[str] = mapped_column(String(16))
    tier: Mapped[str] = mapped_column(String(16))
    is_reference: Mapped[bool] = mapped_column(Boolean, default=False)
    # 各类别的分数、置信区间、题数、分项，以及每道题的通过率（配对比较要用）
    scores_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # 首字延迟、输出速度、错误率、费用
    perf_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # 真伪结论（T6）：replaced | truncated | degraded | suspicious | unknown | consistent
    verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    verdict_ref_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    evidence_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TextReview(Base):
    """SVG 图的人工评分（docs/11 · 11.7）：每人对每张图一个 1 到 5 分，再打会覆盖。只给人看，不计入能力分。"""

    __tablename__ = "text_reviews"
    __table_args__ = (UniqueConstraint("text_job_id", "user_id", name="uq_text_reviews_job_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    text_job_id: Mapped[str] = mapped_column(
        ForeignKey("text_jobs.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    score: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (Index("ix_assets_sha256", "sha256"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    rel_path: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(nullable=True)
    codec: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bit_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    phash: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    probe_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RefFile(Base):
    """用户上传的参考图 / 参考视频。"""

    __tablename__ = "ref_files"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    filename: Mapped[str] = mapped_column(String(255))
    rel_path: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(64))
    bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Inspection(Base):
    __tablename__ = "inspections"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), unique=True, index=True
    )
    verdict: Mapped[str] = mapped_column(String(8))
    score: Mapped[int] = mapped_column(Integer, default=100)
    checks_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    engine_version: Mapped[str] = mapped_column(String(16), default="1.0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("job_id", "user_id", name="uq_review_job_user"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    dims_json: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(128), nullable=True)
    detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
