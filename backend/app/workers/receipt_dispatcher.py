import asyncio
import logging
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from signal import SIGINT, SIGTERM, signal
from types import FrameType

from redis.exceptions import RedisError
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus
from rq.timeouts import JobTimeoutException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.logging import configure_logging, log_context
from backend.app.db.session import SessionLocal
from backend.app.models.enums import RUNNING_PROCESSING_STATUSES, ProcessingStatus
from backend.app.models.receipt import Receipt
from backend.app.services.receipt.receipt_processing_service import (
    PROCESSING_TIMEOUT_SECONDS,
    RECOVERY_GRACE_SECONDS,
    record_processing_failure,
)
from backend.app.workers.queue import (
    dispatch_connection,
    enqueue_receipt,
    receipt_job_id,
)

logger = logging.getLogger(__name__)
QUEUE_CHECK_INTERVAL = timedelta(seconds=30)
DISPATCH_RETRY_DELAY = timedelta(seconds=5)
IDLE_WAIT_SECONDS = 1
DATABASE_RETRY_WAIT_SECONDS = 5


def _check_queued_receipt(receipt: Receipt, now: datetime) -> None:
    """Сверяет статус RQ и выбирает дальнейшее действие для задачи чека."""
    job_id = receipt_job_id(receipt.receipt_id, receipt.processing_version)
    try:
        job = Job.fetch(job_id, connection=dispatch_connection)
        status = job.get_status()
    except NoSuchJobError:
        receipt.processing_status = ProcessingStatus.PENDING_DISPATCH
        receipt.ocr_due_at = now
        return

    if status in {
        JobStatus.FAILED,
        JobStatus.STOPPED,
        JobStatus.CANCELED,
        JobStatus.FINISHED,
    }:
        record_processing_failure(
            receipt,
            RuntimeError("Queue job ended without a saved result"),
            retryable=True,
        )
        return

    receipt.ocr_due_at = now + QUEUE_CHECK_INTERVAL


def advance_due_receipt() -> bool:
    """
    Продвигает одну запись чека, для которой наступил срок обработки.

    Отправляет задачу в очередь, проверяет её состояние или фиксирует
    истечение срока уже выполняющейся попытки.
    """
    now = datetime.now(UTC)
    with SessionLocal.begin() as session:
        receipt = session.scalar(
            select(Receipt)
            .where(Receipt.ocr_due_at <= now)
            .order_by(Receipt.ocr_due_at, Receipt.receipt_id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if receipt is None:
            return False

        status = receipt.processing_status
        with log_context(
            correlation_id=receipt.ocr_correlation_id,
            receipt_id=str(receipt.receipt_id),
            processing_version=receipt.processing_version,
        ):
            deadline = receipt.ocr_due_at
            if status in RUNNING_PROCESSING_STATUSES and deadline is not None:
                elapsed = (
                    (now - deadline).total_seconds()
                    + PROCESSING_TIMEOUT_SECONDS
                    + RECOVERY_GRACE_SECONDS
                )
                record_processing_failure(
                    receipt,
                    JobTimeoutException("Processing deadline exceeded"),
                    retryable=True,
                )
                logger.warning(
                    "Receipt processing deadline exceeded stage=%s elapsed_seconds=%.1f next_status=%s automatic_retries=%s",
                    status,
                    elapsed,
                    receipt.processing_status,
                    receipt.automatic_ocr_retries,
                )
                return True
            try:
                if status == ProcessingStatus.QUEUED:
                    _check_queued_receipt(receipt, now)
                elif status in {
                    ProcessingStatus.PENDING_DISPATCH,
                    ProcessingStatus.RETRY_SCHEDULED,
                }:
                    enqueue_receipt(
                        receipt.receipt_id,
                        receipt.processing_version,
                        receipt.ocr_correlation_id,
                    )
                    receipt.processing_status = ProcessingStatus.QUEUED
                    receipt.ocr_due_at = now + QUEUE_CHECK_INTERVAL
                else:
                    receipt.ocr_due_at = None
            except RedisError:
                logger.warning(
                    "Redis unavailable while dispatching receipt", exc_info=True
                )
                receipt.ocr_due_at = now + DISPATCH_RETRY_DELAY

        return True


async def _run_dispatcher() -> None:
    """Продвигает задачи чеков в цикле и восстанавливает обработчики сигналов."""
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        """Передаёт сигнал остановки в цикл событий."""
        loop.call_soon_threadsafe(stop.set)

    previous_sigterm = signal(SIGTERM, request_stop)
    previous_sigint = signal(SIGINT, request_stop)
    try:
        while not stop.is_set():
            try:
                if await asyncio.to_thread(advance_due_receipt):
                    continue
                delay = IDLE_WAIT_SECONDS
            except SQLAlchemyError:
                logger.exception("Could not advance receipt processing")
                delay = DATABASE_RETRY_WAIT_SECONDS

            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
    finally:
        signal(SIGTERM, previous_sigterm)
        signal(SIGINT, previous_sigint)


def main() -> None:
    """Настраивает журнал и запускает диспетчер обработки чеков."""
    configure_logging()
    asyncio.run(_run_dispatcher())


if __name__ == "__main__":
    main()
