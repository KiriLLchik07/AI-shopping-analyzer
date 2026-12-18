from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class LlmReportJob(Base):
    """Хранит параметры и статус задачи, ссылку на отчёт или сведения о сбое."""

    __tablename__ = "llm_report_jobs"

    job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid4
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    month: Mapped[date] = mapped_column(Date, nullable=False)
    timezone: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    report_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("llm_reports.report_id", ondelete="CASCADE")
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="llm_report_job_status",
        ),
        Index("ix_llm_report_jobs_user_created", "user_id", "created_at", "job_id"),
        Index("ix_llm_report_jobs_status_created", "status", "created_at", "job_id"),
        Index(
            "uq_llm_report_jobs_active_user",
            "user_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )
