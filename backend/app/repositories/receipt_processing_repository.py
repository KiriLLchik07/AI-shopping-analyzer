from collections.abc import Sequence
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.models import Receipt, ReceiptItem
from backend.app.models.enums import ProcessingStatus
from backend.app.schemas.items import ReceiptItemData
from backend.app.schemas.ocr import OcrResult
from backend.app.schemas.orientation import OrientationReport
from backend.app.schemas.parsing import ReceiptParsingResult


class ReceiptProcessingRepository:
    """Обновляет технический статус и результаты обработки чеков в базе."""

    def __init__(self, session: Session) -> None:
        """Сохраняет сессию для операций обработки чеков."""
        self.session = session

    def get_for_update(
        self, receipt_id: UUID, user_id: UUID | None = None
    ) -> Receipt | None:
        """Блокирует строку чека и при необходимости проверяет владельца."""
        query = select(Receipt).where(
            Receipt.receipt_id == receipt_id,
        )

        if user_id is not None:
            query = query.where(
                Receipt.receipt_user_id == user_id,
            )

        return self.session.scalar(query.with_for_update())

    def has_items(self, receipt_id: UUID) -> bool:
        """Проверяет наличие хотя бы одной позиции в чеке."""
        return (
            self.session.scalar(
                select(ReceiptItem.receipt_item_id)
                .where(ReceiptItem.receipt_id == receipt_id)
                .limit(1)
            )
            is not None
        )

    def set_status(
        self,
        receipt: Receipt,
        status: ProcessingStatus,
        clear_error: bool = False,
        orientation_report: OrientationReport | None = None,
        clear_orientation_report: bool = False,
        clear_ocr_result: bool = False,
    ) -> None:
        """Меняет статус обработки и обновляет данные по переданным параметрам."""
        receipt.processing_status = status
        if clear_ocr_result:
            receipt.raw_ocr_text = None
            receipt.ocr_confidence = None
            receipt.ocr_fragments = None
            receipt.parsing_report = None
        if clear_orientation_report:
            receipt.orientation_report = None
        elif orientation_report is not None:
            receipt.orientation_report = orientation_report.model_dump(mode="json")
        if clear_error:
            receipt.processing_error_code = None
            receipt.processing_error_message = None

        self.session.flush()

    def prepare_process(self, receipt: Receipt, replace_items: bool) -> None:
        """
        Подготавливает чек к повторной обработке.

        Повышает версию, фиксирует ревизию позиций и очищает прежние
        результаты обработки и сведения о сбое.
        """
        receipt.processing_version += 1
        receipt.processing_items_revision = receipt.items_revision
        receipt.processing_replace_items = replace_items

        receipt.processing_result_saved_at = None
        receipt.raw_ocr_text = None
        receipt.ocr_confidence = None
        receipt.ocr_fragments = None
        receipt.orientation_report = None
        receipt.parsing_report = None
        receipt.processing_error_code = None
        receipt.processing_error_message = None
        receipt.processing_status = ProcessingStatus.PENDING_DISPATCH

        self.session.flush()

    def store_ocr_result(self, receipt: Receipt, result: OcrResult) -> None:
        """Сохраняет текст и оценки уверенности OCR и переводит чек к разбору."""
        receipt.raw_ocr_text = result.raw_text
        receipt.ocr_confidence = result.confidence
        receipt.ocr_fragments = [
            fragment.model_dump(mode="json") for fragment in result.fragments
        ]
        receipt.processing_status = ProcessingStatus.PARSING
        self.session.flush()

    def store_result(
        self,
        receipt: Receipt,
        items: Sequence[ReceiptItemData],
        raw_ocr_text: str | None,
        saved_at: datetime,
        parsed_receipt: ReceiptParsingResult | None = None,
        name_suggestions: dict[int, str] | None = None,
    ) -> None:
        """
        Сохраняет результат разбора и отмечает обработку успешной.

        Заменяет позиции, если это разрешено, и заполняет отсутствующие
        реквизиты, которые пользователь не редактировал.
        """
        if receipt.processing_replace_items:
            self.session.execute(
                delete(ReceiptItem).where(ReceiptItem.receipt_id == receipt.receipt_id)
            )

        new_items = [
            ReceiptItem(
                receipt_item_id=uuid4(),
                receipt_id=receipt.receipt_id,
                **item.model_dump(),
            )
            for item in items
        ]
        self.session.add_all(new_items)
        if receipt.raw_ocr_text is None:
            receipt.raw_ocr_text = raw_ocr_text
        if parsed_receipt is not None:
            manual_fields = set(receipt.manually_updated_fields or ())
            if receipt.store_name is None and "store_name" not in manual_fields:
                receipt.store_name = parsed_receipt.store_name
            if receipt.total_amount is None and "total_amount" not in manual_fields:
                receipt.total_amount = parsed_receipt.total_amount
            purchased_at = parsed_receipt.purchase_datetime
            if (
                receipt.purchase_datetime is None
                and "purchase_datetime" not in manual_fields
                and purchased_at is not None
                and purchased_at.utcoffset() is not None
            ):
                receipt.purchase_datetime = purchased_at
            qr = parsed_receipt.fiscal_qr
            if qr is not None:
                for field, value in (
                    ("fiscal_drive_number", qr.drive),
                    ("fiscal_document_number", qr.document),
                    ("fiscal_sign", qr.sign),
                ):
                    if field not in manual_fields and getattr(receipt, field) is None:
                        setattr(receipt, field, value)
                duplicate_id = self.session.scalar(
                    select(Receipt.receipt_id)
                    .where(
                        Receipt.receipt_user_id == receipt.receipt_user_id,
                        Receipt.receipt_id != receipt.receipt_id,
                        Receipt.fiscal_drive_number == qr.drive,
                        Receipt.fiscal_document_number == qr.document,
                        Receipt.fiscal_sign == qr.sign,
                    )
                    .order_by(Receipt.created_at, Receipt.receipt_id)
                    .limit(1)
                )
                parsed_receipt = parsed_receipt.model_copy(
                    update={
                        "duplicate_receipt_id": duplicate_id,
                        "warnings": (
                            (
                                *parsed_receipt.warnings,
                                "Чек с такими фискальными реквизитами уже загружен.",
                            )
                            if duplicate_id is not None
                            else parsed_receipt.warnings
                        ),
                    }
                )
            if name_suggestions:
                parsed_receipt = parsed_receipt.model_copy(
                    update={
                        "product_name_suggestions": {
                            new_items[index].receipt_item_id: name
                            for index, name in name_suggestions.items()
                        },
                    }
                )
            report = parsed_receipt.model_dump(
                mode="json", exclude={"raw_ocr_text", "items"}
            )
            for field in (
                "fiscal_qr",
                "duplicate_receipt_id",
                "product_name_suggestions",
            ):
                if report[field] is None:
                    del report[field]
            receipt.parsing_report = report
        receipt.processing_result_saved_at = saved_at
        receipt.processing_status = ProcessingStatus.SUCCEEDED
        receipt.ocr_due_at = None

        receipt.processing_error_code = None
        receipt.processing_error_message = None
        receipt.processing_replace_items = False
        receipt.items_revision += 1

        self.session.flush()
