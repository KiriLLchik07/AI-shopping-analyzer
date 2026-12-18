from typing import Annotated

from fastapi import HTTPException, Query

from backend.app.core.config import analytics_settings
from backend.app.schemas.analytics import (
    AnalyticsMonthComparisonParams,
    AnalyticsPeriodParams,
    MonthComparisonPeriods,
    ResolvedAnalyticsPeriod,
)
from backend.app.services.analytics.analytics_period_service import (
    resolve_analytics_period,
    resolve_month_comparison_periods,
)


def get_analytics_period(
    params: Annotated[AnalyticsPeriodParams, Query()],
) -> ResolvedAnalyticsPeriod:
    """Вычисляет границы периода аналитики и возвращает 422 при неверных параметрах."""
    try:
        return resolve_analytics_period(params, analytics_settings)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def get_month_comparison_periods(
    params: Annotated[AnalyticsMonthComparisonParams, Query()],
) -> MonthComparisonPeriods:
    """Вычисляет границы сравниваемых месяцев и возвращает 422 при ошибке."""
    try:
        return resolve_month_comparison_periods(params, analytics_settings)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
