from typing import Literal

from pydantic import BaseModel, ConfigDict
from rq.timeouts import JobTimeoutException

from backend.app.core.exceptions import ReceiptProcessingConflictError
from backend.app.ocr.exceptions import OcrConfigurationError, OcrRecognitionError
from backend.app.ocr.vision_receipt import VisionUnavailableError
from backend.app.storage.exception import ObjectStorageError


class SafeProcessingError(BaseModel):
    """Описывает публичный код сбоя обработки чека и сообщение для пользователя."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: Literal[
        "processing_conflict",
        "image_storage_unavailable",
        "processing_failed",
        "ocr_not_configured",
        "ocr_failed",
        "processing_timeout",
    ]

    message: str


def is_processing_timeout(error: BaseException | None) -> bool:
    """Проверяет цепочку причин исключения на тайм-аут задачи RQ."""
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, JobTimeoutException):
            return True
        seen.add(id(error))
        error = error.__cause__
    return False


def get_safe_processing_error(
    error: Exception | None,
) -> SafeProcessingError:
    """Подбирает публичный код и сообщение по исключению обработки чека."""
    if is_processing_timeout(error):
        return SafeProcessingError(
            code="processing_timeout",
            message="Обработка чека заняла слишком много времени. Заполните его вручную или повторите распознавание.",
        )
    if isinstance(error, OcrConfigurationError):
        return SafeProcessingError(
            code="ocr_not_configured",
            message="Распознавание чеков временно недоступно. Попробуйте позже.",
        )
    if isinstance(error, VisionUnavailableError):
        return SafeProcessingError(
            code="ocr_failed",
            message="Локальная модель распознавания временно недоступна или не успела ответить.",
        )
    if isinstance(error, OcrRecognitionError):
        return SafeProcessingError(
            code="ocr_failed",
            message="Не удалось распознать текст чека. Попробуйте другое фото или повторите обработку.",
        )
    if isinstance(error, ReceiptProcessingConflictError):
        return SafeProcessingError(
            code="processing_conflict",
            message=(
                "В чеке уже есть товары. "
                "Автоматическая обработка остановлена, "
                "существующие данные сохранены."
            ),
        )

    if isinstance(error, ObjectStorageError):
        return SafeProcessingError(
            code="image_storage_unavailable",
            message=(
                "Не удалось получить изображение чека. "
                "Попробуйте повторить обработку позже."
            ),
        )

    return SafeProcessingError(
        code="processing_failed",
        message=("Не удалось обработать чек. Попробуйте повторить обработку позже."),
    )
