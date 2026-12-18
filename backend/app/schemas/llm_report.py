from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from backend.app.schemas.analytics import AnalyticsPeriodParams

Money = Annotated[Decimal, Field(ge=0, allow_inf_nan=False, decimal_places=2)]
Count = Annotated[int, Field(ge=0, strict=True)]
RuleText = Annotated[
    str,
    StringConstraints(
        strict=True, strip_whitespace=True, min_length=1, max_length=2000
    ),
]


class ReportDto(BaseModel):
    """Определяет общие правила проверки неизменяемых моделей отчётов."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, allow_inf_nan=False, revalidate_instances="always"
    )


class MonthlyReportParams(ReportDto):
    """Описывает запрошенный месяц отчёта и необязательный часовой пояс."""

    month: date
    timezone: str | None = None

    @field_validator("month", mode="before")
    @classmethod
    def validate_month_format(cls, value: object) -> object:
        """Проверяет календарный формат даты, представляющей месяц."""
        return AnalyticsPeriodParams.validate_date_format(value)

    @field_validator("month")
    @classmethod
    def validate_month(cls, value: date) -> date:
        """Проверяет, что дата указывает на первый день поддерживаемого месяца."""
        if value.day != 1 or value <= date(1, 1, 1) or value >= date(9999, 12, 1):
            raise ValueError(
                "month must be the first day of a supported calendar month"
            )
        return value

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        """Проверяет указанный часовой пояс отчёта по базе IANA."""
        return AnalyticsPeriodParams.validate_timezone(value)


class LlmReportJobResponse(ReportDto):
    """Описывает статус генерации, идентификатор готового отчёта или ошибку."""

    job_id: UUID
    month: date
    status: Literal["queued", "running", "succeeded", "failed"]
    report_id: UUID | None
    error_code: str | None
    error_message: str | None


class MonthlyTotals(ReportDto):
    """Описывает сумму и число покупок за календарный месяц."""

    date_from: date
    date_to: date
    total_amount: Money
    purchase_count: Count

    @model_validator(mode="after")
    def validate_calendar_month(self) -> Self:
        """Проверяет, что даты задают один полный календарный месяц."""
        last = monthrange(self.date_from.year, self.date_from.month)[1]
        if self.date_from.day != 1 or self.date_to != self.date_from.replace(day=last):
            raise ValueError("Totals must describe one complete calendar month")
        return self


class ReportCategory(ReportDto):
    """Описывает расходы и число покупок в категории для отчёта."""

    category_name: Annotated[
        str, StringConstraints(strict=True, min_length=1, max_length=100)
    ]
    total_amount: Money
    purchase_count: Count


class ReportWeek(ReportDto):
    """Описывает расходы и число покупок за неделю для отчёта."""

    bucket_start: date
    total_amount: Money
    purchase_count: Count


class MonthlyReportData(ReportDto):
    """Описывает агрегаты двух месяцев и пожелания пользователя для отчёта."""

    schema_version: Literal["monthly-input-v1"] = "monthly-input-v1"
    currency: Literal["RUB"] = "RUB"
    timezone: str
    current: MonthlyTotals
    previous: MonthlyTotals
    categories: tuple[ReportCategory, ...]
    weekly_trends: tuple[ReportWeek, ...] = Field(max_length=6)
    rules: tuple[RuleText, ...] = Field(max_length=20)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Проверяет часовой пояс входных данных отчёта по базе IANA."""
        AnalyticsPeriodParams.validate_timezone(value)
        return value

    @model_validator(mode="after")
    def validate_periods(self) -> Self:
        """Проверяет, что сравнение использует непосредственно предыдущий месяц."""
        if self.current.date_from <= date(1, 1, 1):
            raise ValueError("Previous month is outside the supported date range")
        if self.previous.date_to != self.current.date_from - timedelta(days=1):
            raise ValueError("Comparison must use the immediately preceding month")
        return self


class ReportRecommendation(ReportDto):
    """Описывает заголовок, обоснование и действие одной рекомендации."""

    title: Annotated[
        str,
        StringConstraints(
            strict=True, strip_whitespace=True, min_length=1, max_length=160
        ),
    ]
    reason: Annotated[
        str,
        StringConstraints(
            strict=True, strip_whitespace=True, min_length=1, max_length=1000
        ),
    ]
    action: Annotated[
        str,
        StringConstraints(
            strict=True, strip_whitespace=True, min_length=1, max_length=1000
        ),
    ]


class MonthlyReportResult(ReportDto):
    """Описывает версию схемы, сводку и рекомендации месячного отчёта."""

    schema_version: Literal["monthly-report-v1"]
    summary: Annotated[
        str,
        StringConstraints(
            strict=True, strip_whitespace=True, min_length=1, max_length=2000
        ),
    ]
    recommendations: tuple[ReportRecommendation, ...] = Field(
        min_length=3, max_length=5
    )


class LlmProviderInfo(ReportDto):
    """Описывает имена провайдера и модели, сформировавших отчёт."""

    provider_name: str = Field(min_length=1, max_length=64, pattern=r"\S")
    model_name: str = Field(min_length=1, max_length=128, pattern=r"\S")


class LlmReportSummary(LlmProviderInfo):
    """Описывает период и метаданные сохранённого отчёта."""

    model_config = ConfigDict(from_attributes=True)

    report_id: UUID
    period_start: date
    period_end: date
    timezone: str
    prompt_version: str
    schema_version: str
    created_at: AwareDatetime


class LlmReportResponse(LlmReportSummary):
    """Описывает сохранённый отчёт с исходными агрегатами и результатом."""

    input_data: MonthlyReportData
    report_data: MonthlyReportResult


class LlmReportListParams(ReportDto):
    """Описывает номер и размер страницы списка отчётов."""

    page: int = Field(default=1, ge=1, le=1_000_000)
    page_size: int = Field(default=20, ge=1, le=100)


class LlmReportListResponse(ReportDto):
    """Описывает страницу сохранённых отчётов и общее число результатов."""

    items: tuple[LlmReportSummary, ...]
    page: int
    page_size: int
    total: Count
    total_pages: Count
