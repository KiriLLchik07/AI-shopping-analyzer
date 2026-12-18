import logging
import signal
from collections.abc import Callable
from threading import Event

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from backend.app.core.config import analytics_settings, setting
from backend.app.core.exceptions import (
    InvalidSessionError,
    LlmReportInputError,
    LlmReportStorageUnavailableError,
)
from backend.app.core.logging import configure_logging
from backend.app.db.session import SessionLocal
from backend.app.llm.exceptions import LlmProviderError, NoConfirmedPurchasesError
from backend.app.llm.factory import get_llm_provider
from backend.app.llm.interface import LlmProvider
from backend.app.services.reports.llm_report_queue import LlmReportQueue
from backend.app.services.reports.llm_report_service import LlmReportService

logger = logging.getLogger(__name__)
lock_engine = create_engine(
    setting.database_url, poolclass=NullPool, isolation_level="AUTOCOMMIT"
)
report_worker_lock = text("SELECT pg_try_advisory_lock(1477931791, 1)")


def process_next_report(
    provider_factory: Callable[[], LlmProvider] = get_llm_provider,
) -> bool:
    """Забирает и выполняет одну задачу генерации под блокировкой PostgreSQL."""
    queue = LlmReportQueue(SessionLocal)
    with lock_engine.connect() as lock:
        if not lock.scalar(report_worker_lock):
            return False
        claimed = queue.claim()
        if claimed is None:
            return False
        job_id, user_id, params = claimed
        try:
            LlmReportService(
                SessionLocal, provider_factory(), analytics_settings
            ).create_monthly(user_id, params, job_id=job_id)
        except LlmProviderError as error:
            queue.fail(job_id, type(error).code, type(error).message)
        except NoConfirmedPurchasesError:
            queue.fail(
                job_id,
                "llm_no_confirmed_purchases",
                "За выбранный месяц нет подтверждённых покупок.",
            )
        except LlmReportInputError:
            queue.fail(job_id, "llm_invalid_input", LlmReportInputError.default_detail)
        except LlmReportStorageUnavailableError:
            queue.fail(
                job_id,
                "llm_storage_unavailable",
                LlmReportStorageUnavailableError.default_detail,
            )
        except InvalidSessionError:
            queue.fail(
                job_id, "llm_owner_missing", "Владелец отчёта больше недоступен."
            )
        except Exception as error:  # noqa: BLE001
            logger.error(
                "Monthly report job %s failed: %s", job_id, type(error).__name__
            )
            queue.fail(job_id, LlmProviderError.code, LlmProviderError.message)
        return True


def main() -> None:
    """Запускает цикл генерации отчётов до сигнала остановки."""
    configure_logging()
    stop = Event()

    def request_stop(_signum, _frame) -> None:
        """Устанавливает флаг завершения цикла генерации."""
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    while not stop.is_set():
        try:
            if process_next_report():
                continue
        except SQLAlchemyError as error:
            logger.warning(
                "Monthly report queue is unavailable: %s", type(error).__name__
            )
        stop.wait(2)


if __name__ == "__main__":
    main()
