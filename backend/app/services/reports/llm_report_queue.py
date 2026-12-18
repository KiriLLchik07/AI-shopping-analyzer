import logging
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.exceptions import (
    InvalidSessionError,
    LlmReportStorageUnavailableError,
)
from backend.app.models import LlmReportJob, User
from backend.app.schemas.llm_report import LlmReportJobResponse, MonthlyReportParams

logger = logging.getLogger(__name__)


class LlmReportQueue:
    """Управляет очередью генерации отчётов в PostgreSQL."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        """Сохраняет фабрику сессий для операций с очередью."""
        self.session_factory = session_factory

    def submit(
        self, user_id: UUID, params: MonthlyReportParams
    ) -> LlmReportJobResponse:
        """Добавляет задачу или возвращает уже активную задачу пользователя."""
        try:
            with self.session_factory.begin() as session:
                owner = session.scalar(
                    select(User.user_id)
                    .where(User.user_id == user_id)
                    .with_for_update()
                )
                if owner is None:
                    raise InvalidSessionError()
                job = session.scalar(
                    select(LlmReportJob).where(
                        LlmReportJob.user_id == user_id,
                        LlmReportJob.status.in_(("queued", "running")),
                    )
                )
                if job is None:
                    job = LlmReportJob(
                        user_id=user_id, month=params.month, timezone=params.timezone
                    )
                    session.add(job)
                    session.flush()
                return LlmReportJobResponse.model_validate(job, from_attributes=True)
        except SQLAlchemyError:
            logger.warning("Could not submit monthly report job")
            raise LlmReportStorageUnavailableError() from None

    def latest(self, user_id: UUID) -> LlmReportJobResponse | None:
        """Возвращает состояние последней задачи генерации отчёта пользователя."""
        try:
            with self.session_factory() as session:
                job = session.scalar(
                    select(LlmReportJob)
                    .where(LlmReportJob.user_id == user_id)
                    .order_by(
                        LlmReportJob.created_at.desc(), LlmReportJob.job_id.desc()
                    )
                    .limit(1)
                )
                return (
                    LlmReportJobResponse.model_validate(job, from_attributes=True)
                    if job
                    else None
                )
        except SQLAlchemyError:
            logger.warning("Could not read monthly report job status")
            raise LlmReportStorageUnavailableError() from None

    def claim(self) -> tuple[UUID, UUID, MonthlyReportParams] | None:
        """Отмечает прерванные задачи ошибкой и забирает старейшую ожидающую задачу."""
        with self.session_factory.begin() as session:
            session.execute(
                update(LlmReportJob)
                .where(LlmReportJob.status == "running")
                .values(
                    status="failed",
                    error_code="llm_generation_interrupted",
                    error_message="Генерация прервалась. Создайте отчёт повторно.",
                )
            )
            job = session.scalar(
                select(LlmReportJob)
                .where(LlmReportJob.status == "queued")
                .order_by(LlmReportJob.created_at, LlmReportJob.job_id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            job.status = "running"
            return (
                job.job_id,
                job.user_id,
                MonthlyReportParams(month=job.month, timezone=job.timezone),
            )

    def fail(self, job_id: UUID, code: str, message: str) -> None:
        """Фиксирует код и сообщение сбоя для выполняющейся задачи."""
        with self.session_factory.begin() as session:
            session.execute(
                update(LlmReportJob)
                .where(LlmReportJob.job_id == job_id, LlmReportJob.status == "running")
                .values(status="failed", error_code=code, error_message=message)
            )
