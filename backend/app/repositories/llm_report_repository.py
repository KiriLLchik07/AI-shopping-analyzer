from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models import LlmReport, User
from backend.app.schemas.llm_report import (
    LlmProviderInfo,
    MonthlyReportData,
    MonthlyReportResult,
)


class LlmReportRepository:
    """Читает и сохраняет отчёты о покупках в базе данных."""

    def __init__(self, session: Session) -> None:
        """Сохраняет сессию для чтения и записи отчётов."""
        self.session = session

    def get_for_user(self, user_id: UUID, report_id: UUID) -> LlmReport | None:
        """Ищет отчёт по идентификатору и проверяет его принадлежность пользователю."""
        return self.session.scalar(
            select(LlmReport).where(
                LlmReport.user_id == user_id, LlmReport.report_id == report_id
            )
        )

    def count_for_user(self, user_id: UUID) -> int:
        """Подсчитывает сохранённые отчёты пользователя."""
        return self.session.scalar(
            select(func.count())
            .select_from(LlmReport)
            .where(LlmReport.user_id == user_id)
        )

    def list_for_user(self, user_id: UUID, limit: int, offset: int):
        """Возвращает метаданные страницы отчётов, начиная с последних."""
        return (
            self.session.execute(
                select(
                    LlmReport.report_id,
                    LlmReport.period_start,
                    LlmReport.period_end,
                    LlmReport.timezone,
                    LlmReport.prompt_version,
                    LlmReport.schema_version,
                    LlmReport.provider_name,
                    LlmReport.model_name,
                    LlmReport.created_at,
                )
                .where(LlmReport.user_id == user_id)
                .order_by(LlmReport.created_at.desc(), LlmReport.report_id.desc())
                .limit(limit)
                .offset(offset)
            )
            .mappings()
            .all()
        )

    def lock_owner(self, user_id: UUID) -> bool:
        """Блокирует строку владельца отчёта в режиме FOR KEY SHARE."""
        owner = self.session.scalar(
            select(User.user_id)
            .where(User.user_id == user_id)
            .with_for_update(read=True, key_share=True)
        )
        return owner is not None

    def create(
        self,
        user_id: UUID,
        data: MonthlyReportData,
        result: MonthlyReportResult,
        provider: LlmProviderInfo,
        prompt_version: str,
    ) -> LlmReport:
        """Сохраняет отчёт, исходные агрегаты и сведения о модели в текущей транзакции."""
        report = LlmReport(
            user_id=user_id,
            period_start=data.current.date_from,
            period_end=data.current.date_to,
            timezone=data.timezone,
            input_data=data.model_dump(mode="json"),
            report_data=result.model_dump(mode="json"),
            prompt_version=prompt_version,
            schema_version=result.schema_version,
            provider_name=provider.provider_name,
            model_name=provider.model_name,
        )
        self.session.add(report)
        self.session.flush()
        return report
