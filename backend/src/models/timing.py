from datetime import datetime

from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class TimingRecord(Base):
    """到场后补交的换场实测工时，按场次和修订号只增登记。

    补录照收：任何来源都不覆盖旧记录；同一修订号允许出现多条，
    若同号实测值不一致，复盘时按缺测处理。
    """

    __tablename__ = "timing_records"
    __table_args__ = (
        UniqueConstraint("sample_id", "revision", "measured_min", name="uq_timing_revision_value"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    sample_id: Mapped[str] = mapped_column(String(120), index=True)
    revision: Mapped[int] = mapped_column()
    measured_min: Mapped[float] = mapped_column()
    source: Mapped[str] = mapped_column(String(40), default="late")
    actor: Mapped[str] = mapped_column(String(160))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class BiasVersion(Base):
    """估偏复盘的一次异步重算。

    每次收计时都登记一个新版本；成功版本的 report 同时携带偏差范围和
    计时依据快照，读取端只取最新成功版本，实现重算期间的一次性切换。
    """

    __tablename__ = "bias_versions"
    __table_args__ = (UniqueConstraint("version_no", name="uq_bias_version_no"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    version_no: Mapped[int] = mapped_column(index=True)
    trigger_record_id: Mapped[str | None] = mapped_column(ForeignKey("timing_records.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    lease: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attempts: Mapped[int] = mapped_column(default=0)
    actor: Mapped[str] = mapped_column(String(160))
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
