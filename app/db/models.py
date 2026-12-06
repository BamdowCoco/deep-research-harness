"""数据模型：运行、步骤、来源、证据、报告。

设计要点：
- ``runs`` 是业务真相，``run_steps`` 按 ``(run_id, seq)`` 唯一，支撑回放与断点；
- ``sources`` 按 ``(run_id, url)`` 去重，避免同页重复抓取；
- ``evidence`` 保留原文引用句，报告里的每条结论都要能指回来。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RunStatus:
    QUEUED = "queued"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    SOURCES_READY = "sources_ready"
    EVIDENCE_READY = "evidence_ready"
    COMPLETED = "completed"
    #: 报告已生成、但收尾环节（沙箱/审批）出错。比 failed 诚实：
    #: 读者拿到的是完整报告，失败的是后续步骤，不该让整次运行看起来白跑。
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BUDGET_EXHAUSTED = "budget_exhausted"


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    #: 自增序号：UUID 主键随机，排序与翻页需要一个稳定且随创建递增的键。
    seq_no: Mapped[int] = mapped_column(BigInteger, autoincrement=True, unique=True)
    topic: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default=RunStatus.QUEUED, index=True)

    allow_code: Mapped[bool] = mapped_column(default=False)
    #: 是否让模型把课题收窄成一句更准的标题；关闭时直接用用户输入的课题。
    auto_title: Mapped[bool] = mapped_column(default=True)
    budget_max_steps: Mapped[int] = mapped_column(Integer, default=24)
    budget_max_tokens: Mapped[int] = mapped_column(Integer, default=200_000)
    budget_max_cost_cents: Mapped[int] = mapped_column(Integer, default=500)
    used_steps: Mapped[int] = mapped_column(Integer, default=0)
    used_tokens: Mapped[int] = mapped_column(Integer, default=0)
    #: 输入/输出分开记账：DeepSeek 两者单价差 4 倍，混在一起算费用会失真。
    used_prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    used_completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    #: 其中命中缓存的输入 token：单价约为未命中的 1/4，不单独记账会多算钱。
    used_cache_hit_tokens: Mapped[int] = mapped_column(Integer, default=0)
    used_cost_cents: Mapped[int] = mapped_column(Integer, default=0)

    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(default=False)

    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RunStep(Base):
    __tablename__ = "run_steps"
    __table_args__ = (UniqueConstraint("run_id", "seq", name="uq_step_seq"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_cents: Mapped[int] = mapped_column(Integer, default=0)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, server_default=func.now()
    )


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("run_id", "url", name="uq_source_url"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(512))
    title: Mapped[str] = mapped_column(String(255), default="")
    domain: Mapped[str] = mapped_column(String(255), default="")
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: 正文来源：body=抓到的正文，snippet=抓不到正文时退回的摘要。
    text_source: Mapped[str] = mapped_column(String(16), default="body", server_default="body")
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, server_default=func.now()
    )


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("run_id", "dedup_key", name="uq_evidence_dedup"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    quote: Mapped[str] = mapped_column(Text)
    #: 这条证据对应哪个子问题：写作时按问题组织，读者能看出「答的是哪一问」。
    question: Mapped[str | None] = mapped_column(String(300), nullable=True)
    verdict: Mapped[str] = mapped_column(String(16), default="neutral")
    relevance: Mapped[float] = mapped_column(Float, default=0.0)
    dedup_key: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, server_default=func.now()
    )


class Approval(Base):
    """代码执行前的人工确认；与 run 一一对应，最多一条待处理。"""

    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    code: Mapped[str] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    approver_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, server_default=func.now()
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), unique=True)
    markdown: Mapped[str] = mapped_column(Text)
    citations: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    verified_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, server_default=func.now()
    )

class AppSetting(Base):
    """运行时配置：模型 API、检索源、调试模式。

    为什么是单行表而不是环境变量
        设置页要能改、能测、改完立刻生效；环境变量改一次要重启进程，演示和排障都不方便。
        单行（``id=1``）足够：这是「这台部署怎么调」而不是「多租户各自的配置」。

    为什么 API key 原样存库
        本地私有化部署的前提就是这台机器的库只有自己人能看到；加密会把密钥管理
        再引进来一层，收益不大。对外只返回掩码，接口不会回显完整 key。
    """

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)

    llm_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    llm_base_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    llm_api_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    llm_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    llm_verify_error: Mapped[str | None] = mapped_column(String(500), nullable=True)

    search_provider: Mapped[str] = mapped_column(String(16), default="mock")
    #: 检索服务单独用的 key（Tavily 等）；为空时回退到 llm_api_key（DeepSeek 搜索共用）。
    search_api_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    debug_mode: Mapped[bool] = mapped_column(default=False)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )
