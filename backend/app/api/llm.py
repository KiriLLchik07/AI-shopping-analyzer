from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from backend.app.api.dependencies.auth import get_current_user_id
from backend.app.api.dependencies.llm import (
    get_llm_report_queue,
    get_llm_report_read_service,
)
from backend.app.schemas.llm_report import (
    LlmReportJobResponse,
    LlmReportListParams,
    LlmReportListResponse,
    LlmReportResponse,
    MonthlyReportParams,
)
from backend.app.services.reports.llm_report_queue import LlmReportQueue
from backend.app.services.reports.llm_report_read_service import LlmReportReadService

router = APIRouter(prefix="/api/llm/reports", tags=["llm"])


@router.get("", response_model=LlmReportListResponse)
def list_reports(
    params: Annotated[LlmReportListParams, Query()],
    user_id: Annotated[UUID, Depends(get_current_user_id)],
    service: Annotated[LlmReportReadService, Depends(get_llm_report_read_service)],
    response: Response,
) -> LlmReportListResponse:
    """Возвращает список сохранённых отчётов пользователя с учётом параметров запроса."""
    response.headers["Cache-Control"] = "no-store"
    return service.list_reports(user_id, params)


@router.post(
    "/monthly",
    response_model=LlmReportJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_monthly_report(
    params: MonthlyReportParams,
    user_id: Annotated[UUID, Depends(get_current_user_id)],
    queue: Annotated[LlmReportQueue, Depends(get_llm_report_queue)],
    response: Response,
) -> LlmReportJobResponse:
    """Ставит задачу генерации месячного отчёта в очередь."""
    response.headers["Cache-Control"] = "no-store"
    return queue.submit(user_id, params)


@router.get("/monthly/status", response_model=LlmReportJobResponse | None)
def monthly_report_status(
    user_id: Annotated[UUID, Depends(get_current_user_id)],
    queue: Annotated[LlmReportQueue, Depends(get_llm_report_queue)],
    response: Response,
) -> LlmReportJobResponse | None:
    """Возвращает статус последней задачи генерации отчёта пользователя."""
    response.headers["Cache-Control"] = "no-store"
    return queue.latest(user_id)


@router.get("/{report_id}", response_model=LlmReportResponse)
def get_report(
    report_id: UUID,
    user_id: Annotated[UUID, Depends(get_current_user_id)],
    service: Annotated[LlmReportReadService, Depends(get_llm_report_read_service)],
    response: Response,
) -> LlmReportResponse:
    """Возвращает сохранённый отчёт пользователя по идентификатору."""
    response.headers["Cache-Control"] = "no-store"
    return service.get_report(user_id, report_id)
