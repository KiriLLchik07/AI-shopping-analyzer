from backend.app.db.session import SessionLocal
from backend.app.services.reports.llm_report_queue import LlmReportQueue
from backend.app.services.reports.llm_report_read_service import LlmReportReadService


def get_llm_report_queue() -> LlmReportQueue:
    """Создаёт очередь генерации отчётов с фабрикой сессий базы данных."""
    return LlmReportQueue(SessionLocal)


def get_llm_report_read_service() -> LlmReportReadService:
    """Создаёт сервис чтения отчётов с фабрикой сессий базы данных."""
    return LlmReportReadService(SessionLocal)
