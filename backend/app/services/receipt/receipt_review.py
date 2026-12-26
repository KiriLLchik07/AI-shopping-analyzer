from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime

from pydantic import ValidationError

from backend.app.core.config import parsing_settings
from backend.app.core.exceptions import BusinessRuleError, ConflictError
from backend.app.models.enums import ProcessingStatus, ReceiptReviewStatus
from backend.app.models.receipt import Receipt, ReceiptItem
from backend.app.schemas.items import ReceiptItemData
from backend.app.services.receipt.receipt_arithmetic import validate_receipt_arithmetic


def mark_ready_for_review(receipt: Receipt) -> None:
    """Переводит чек на проверку и убирает дату подтверждения."""
    receipt.receipt_status = ReceiptReviewStatus.NEEDS_REVIEW
    receipt.confirmed_at = None


def invalidate_confirmation(receipt: Receipt) -> None:
    """Сбрасывает дату подтверждения и возвращает подтверждённый чек на проверку."""
    if receipt.receipt_status == ReceiptReviewStatus.CONFIRMED:
        mark_ready_for_review(receipt)
    else:
        receipt.confirmed_at = None


def apply_metadata_edit(receipt: Receipt, changes: Mapping[str, object]) -> None:
    """Применяет правки реквизитов и запоминает поля, изменённые вручную."""
    for field, value in changes.items():
        setattr(receipt, field, value)
    receipt.manually_updated_fields = sorted(
        set(receipt.manually_updated_fields or ()) | changes.keys()
    )
    invalidate_confirmation(receipt)


def record_item_edit(receipt: Receipt) -> None:
    """Повышает ревизию позиций и сбрасывает подтверждение чека."""
    receipt.items_revision += 1
    invalidate_confirmation(receipt)


def begin_manual_review(receipt: Receipt) -> bool:
    """Переводит черновик с окончательным сбоем OCR на ручную проверку."""
    if (
        receipt.processing_status != ProcessingStatus.FAILED
        or receipt.receipt_status
        not in {
            ReceiptReviewStatus.DRAFT,
            ReceiptReviewStatus.NEEDS_REVIEW,
        }
    ):
        raise ConflictError("Ручная проверка доступна после сбоя обработки.")
    if receipt.receipt_status == ReceiptReviewStatus.NEEDS_REVIEW:
        return False

    mark_ready_for_review(receipt)
    return True


def confirm(
    receipt: Receipt,
    load_items: Callable[[], Sequence[ReceiptItem]],
) -> Sequence[ReceiptItem] | None:
    """Подтверждает чек после проверки и возвращает позиции нового подтверждения."""
    if receipt.receipt_status not in {
        ReceiptReviewStatus.NEEDS_REVIEW,
        ReceiptReviewStatus.CONFIRMED,
    }:
        raise ConflictError("Only a receipt awaiting review can be confirmed")
    if (
        receipt.receipt_status == ReceiptReviewStatus.CONFIRMED
        and receipt.confirmed_at is not None
    ):
        return None
    if receipt.purchase_datetime is None:
        raise BusinessRuleError("Укажите дату покупки перед подтверждением.")
    fiscal_qr = (receipt.parsing_report or {}).get("fiscal_qr")
    if fiscal_qr and fiscal_qr.get("operation") in {"2", "4"}:
        raise BusinessRuleError(
            "Возврат по фискальному QR пока нельзя подтвердить как покупку."
        )

    try:
        receipt_items = load_items()
        items = [ReceiptItemData.model_validate(item) for item in receipt_items]
    except ValidationError as error:
        raise BusinessRuleError(
            "Проверьте значения товарных позиций: числа должны быть "
            "конечными и неотрицательными, количество - положительным."
        ) from error

    validate_receipt_arithmetic(
        items, receipt.total_amount, tolerance=parsing_settings.total_tolerance
    )
    receipt.receipt_status = ReceiptReviewStatus.CONFIRMED
    receipt.confirmed_at = datetime.now(UTC)
    return receipt_items
