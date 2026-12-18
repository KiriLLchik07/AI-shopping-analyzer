import re
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from backend.app.schemas.validation import validate_timezone_name


class AnalyticsPeriod(StrEnum):
    """Описывает готовые периоды аналитики и произвольный период."""

    CURRENT_MONTH = "current_month"
    PREVIOUS_MONTH = "previous_month"
    LAST_7_DAYS = "last_7_days"
    LAST_30_DAYS = "last_30_days"
    CUSTOM = "custom"


class AnalyticsPeriodParams(BaseModel):
    """Описывает выбор периода аналитики и его часового пояса."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    period: AnalyticsPeriod | None = None
    date_from: date | None = Field(
        default=None, description="Начало периода включительно, YYYY-MM-DD."
    )
    date_to: date | None = Field(
        default=None, description="Конец периода включительно, YYYY-MM-DD."
    )
    timezone: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Часовой пояс IANA, например Asia/Omsk.",
    )

    @field_validator("date_from", "date_to", mode="before")
    @classmethod
    def validate_date_format(cls, value: object) -> object:
        """Принимает календарную дату или строку формата YYYY-MM-DD."""
        if value is None or (
            isinstance(value, date) and not isinstance(value, datetime)
        ):
            return value
        if isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
        ):
            return value
        raise ValueError("Use a calendar date in YYYY-MM-DD format")

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        """Проверяет часовой пояс аналитики по базе IANA, если он задан."""
        return validate_timezone_name(value) if value is not None else None

    @model_validator(mode="after")
    def validate_period(self) -> Self:
        """Проверяет полноту и порядок дат и их совместимость с видом периода."""
        has_start = self.date_from is not None
        has_end = self.date_to is not None
        if has_start != has_end:
            raise ValueError("Provide both date_from and date_to")
        if self.period == AnalyticsPeriod.CUSTOM and not has_start:
            raise ValueError("A custom period requires date_from and date_to")
        if self.date_from is not None and self.date_to is not None:
            if self.period not in {None, AnalyticsPeriod.CUSTOM}:
                raise ValueError("Do not combine a preset period with explicit dates")
            if self.date_from > self.date_to:
                raise ValueError("date_from must not be later than date_to")
            if self.date_to == date.max:
                raise ValueError("date_to must be earlier than 9999-12-31")
        return self


class ResolvedAnalyticsPeriod(BaseModel):
    """Описывает календарный период и соответствующие границы запроса в UTC."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    period: AnalyticsPeriod
    date_from: date
    date_to: date
    timezone: str
    start_at: AwareDatetime = Field(
        description="Начало SQL-диапазона в UTC включительно."
    )
    end_at: AwareDatetime = Field(
        description="Конец SQL-диапазона в UTC исключительно."
    )


class ProductSort(StrEnum):
    """Описывает сортировку товаров по расходам или числу покупок."""

    AMOUNT = "amount"
    FREQUENCY = "frequency"


class TrendGroup(StrEnum):
    """Описывает группировку покупок по дням, неделям или месяцам."""

    DAY = "day"
    WEEK = "week"
    MONTH = "month"


class AnalyticsLimitParams(AnalyticsPeriodParams):
    """Описывает период аналитики и максимальный размер результата."""

    limit: int = Field(default=10, ge=1, le=100)


class AnalyticsProductsParams(AnalyticsLimitParams):
    """Описывает период, сортировку и лимит списка товаров."""

    sort_by: ProductSort = ProductSort.AMOUNT


class AnalyticsTrendsParams(AnalyticsPeriodParams):
    """Описывает период и шаг группировки динамики покупок."""

    group_by: TrendGroup = TrendGroup.DAY


AnalyticsMoney = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
PurchaseCount = Annotated[int, Field(ge=0, description="Количество разных чеков.")]


class AnalyticsSummaryResponse(BaseModel):
    """Описывает общую сумму и число покупок за выбранный период."""

    period: ResolvedAnalyticsPeriod
    total_amount: AnalyticsMoney
    purchase_count: PurchaseCount


class CategoryAnalyticsItem(BaseModel):
    """Описывает сумму расходов и число покупок для одной категории."""

    category_id: UUID | None
    category_name: str
    total_amount: AnalyticsMoney
    purchase_count: PurchaseCount


class AnalyticsCategoriesResponse(BaseModel):
    """Описывает расходы по категориям за выбранный период."""

    period: ResolvedAnalyticsPeriod
    items: list[CategoryAnalyticsItem]


class ProductAnalyticsItem(BaseModel):
    """Описывает сумму расходов и число покупок для одного товара."""

    product_name: str
    total_amount: AnalyticsMoney
    purchase_count: PurchaseCount


class AnalyticsProductsResponse(BaseModel):
    """Описывает ранжированный список товаров и параметры его построения."""

    period: ResolvedAnalyticsPeriod
    sort_by: ProductSort
    limit: int
    items: list[ProductAnalyticsItem]


class StoreAnalyticsItem(BaseModel):
    """Описывает сумму расходов и число покупок в одном магазине."""

    store_name: str | None
    total_amount: AnalyticsMoney
    purchase_count: PurchaseCount


class AnalyticsStoresResponse(BaseModel):
    """Описывает расходы по магазинам за выбранный период и лимит списка."""

    period: ResolvedAnalyticsPeriod
    limit: int
    items: list[StoreAnalyticsItem]


class TrendAnalyticsPoint(BaseModel):
    """Описывает сумму и число покупок за один календарный интервал."""

    bucket_start: date = Field(
        description="Начало календарного интервала в выбранном часовом поясе; неделя начинается с понедельника."
    )
    total_amount: AnalyticsMoney
    purchase_count: PurchaseCount


class AnalyticsTrendsResponse(BaseModel):
    """Описывает динамику покупок за период с выбранным шагом группировки."""

    period: ResolvedAnalyticsPeriod
    group_by: TrendGroup
    points: list[TrendAnalyticsPoint]


class AnalyticsMonthComparisonParams(BaseModel):
    """Описывает часовой пояс для сравнения покупок по месяцам."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    timezone: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        """Проверяет, что указанный часовой пояс есть в базе IANA."""
        return AnalyticsPeriodParams.validate_timezone(value)


class MonthComparisonPeriods(BaseModel):
    """Описывает границы сравниваемых месяцев и момент формирования сравнения."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    timezone: str
    as_of: AwareDatetime
    current_start: AwareDatetime
    current_end: AwareDatetime
    previous_start: AwareDatetime
    previous_end: AwareDatetime


class MonthComparisonTotal(BaseModel):
    """Описывает сумму и число покупок в одном сравниваемом интервале."""

    start_at: AwareDatetime
    end_at: AwareDatetime = Field(description="Исключительная верхняя граница периода.")
    total_amount: AnalyticsMoney
    purchase_count: PurchaseCount


class AnalyticsMonthComparisonResponse(BaseModel):
    """Описывает итоги двух месяцев и изменения расходов и числа покупок."""

    timezone: str
    as_of: AwareDatetime
    comparison_basis: Literal["month_to_date"] = "month_to_date"
    current: MonthComparisonTotal
    previous: MonthComparisonTotal
    amount_change: Decimal = Field(allow_inf_nan=False)
    amount_change_percent: Decimal | None = Field(
        allow_inf_nan=False,
        description="null, если прошлое значение равно нулю, а текущее — нет.",
    )
    purchase_count_change: int
    purchase_count_change_percent: Decimal | None = Field(allow_inf_nan=False)
