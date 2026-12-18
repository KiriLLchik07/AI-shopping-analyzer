import argparse
import logging

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from backend.app.db.session import SessionLocal
from backend.app.models.object_cleanup_task import ObjectCleanupTask
from backend.app.services.receipt.object_cleanup_service import cleanup_one
from backend.app.storage.exception import ObjectStorageError
from backend.app.storage.factory import get_object_storage

logger = logging.getLogger(__name__)


def main() -> int:
    """
    Обрабатывает накопленные задачи удаления изображений чеков.

    Требует подтверждения остановки загрузок. Возвращает код 1 при
    ошибке инициализации или сбое хотя бы одной задачи.
    """
    parser = argparse.ArgumentParser(
        description="Clean up objects from failed uploads and deleted receipts"
    )

    parser.add_argument(
        "--uploads-stopped",
        action="store_true",
        help="Confirm that all upload processes have been stopped",
    )

    args = parser.parse_args()

    if not args.uploads_stopped:
        parser.error(
            "Finish active uploads and stop all backend processes, "
            "then pass --uploads-stopped"
        )

    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s: %(message)s",
    )

    try:
        object_storage = get_object_storage()

        with SessionLocal() as session:
            receipt_ids = list(
                session.scalars(
                    select(ObjectCleanupTask.receipt_id).order_by(
                        ObjectCleanupTask.created_at, ObjectCleanupTask.receipt_id
                    )
                ).all()
            )

    except Exception:
        logger.exception("Could not initialize cleanup")
        return 1

    failures = 0
    for receipt_id in receipt_ids:
        try:
            result = cleanup_one(
                receipt_id=receipt_id,
                session_factory=SessionLocal,
                object_storage=object_storage,
            )
        except (SQLAlchemyError, ObjectStorageError):
            failures += 1
            logger.exception(
                "Cleanup failed for receipt %s; rerun the command",
                receipt_id,
            )
        else:
            logger.info(
                "Receipt %s: %s",
                receipt_id,
                result,
            )

    logger.info(
        "Processed %s tasks; failures: %s",
        len(receipt_ids),
        failures,
    )

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
