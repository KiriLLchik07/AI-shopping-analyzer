from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

NonBlankText = Annotated[str, Field(min_length=1, pattern=r"\S")]
Amount = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
Quantity = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]
Confidence = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class ParsedReceiptItem(BaseModel):
    """Описывает извлечённые поля позиции чека и уверенность OCR."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    raw_name: NonBlankText
    normalized_name: NonBlankText | None = None
    suggested_category_id: UUID | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    category_rule_version: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    quantity: Quantity | None = None
    unit: NonBlankText | None = None
    unit_price: Amount | None = None
    total_price: Amount | None = None
    discount_amount: Amount | None = None
    confidence: Confidence | None = None


class TotalsCheckStatus(StrEnum):
    """Описывает результаты сверки итоговой суммы с суммой позиций."""

    MATCHED = "matched"
    WITHIN_TOLERANCE = "within_tolerance"
    MISMATCH = "mismatch"
    INCOMPLETE = "incomplete"
    MISSING_TOTAL = "missing_total"
    NO_ITEMS = "no_items"


class ReceiptTotalsCheck(BaseModel):
    """Описывает результат сверки, расхождение, допуск и полноту сумм позиций."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: TotalsCheckStatus
    items_sum: Amount | None
    difference: Decimal | None = Field(allow_inf_nan=False)
    tolerance: Amount
    item_count: int = Field(ge=0)
    missing_amount_count: int = Field(ge=0)


class FiscalReceiptQr(BaseModel):
    """Описывает реквизиты локально прочитанного фискального QR."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    purchase_datetime: datetime
    has_seconds: bool = False
    total_amount: Amount
    drive: str = Field(pattern=r"^(?:[0-9]{12}|[0-9]{16})$")
    document: str = Field(pattern=r"^[0-9]{1,10}$")
    sign: str = Field(pattern=r"^[0-9]{1,10}$")
    operation: Literal["1", "2", "3", "4"]


class ReceiptParsingReport(BaseModel):
    """Описывает извлечённые реквизиты чека, предупреждения и сверку итогов."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    store_name: NonBlankText | None = None
    purchase_datetime: datetime | None = None
    total_amount: Amount | None = None
    warnings: tuple[NonBlankText, ...] = ()
    totals_check: ReceiptTotalsCheck | None = None
    item_confidence_method: Literal["min_ocr_fragment_v1"] | None = None
    fiscal_qr: FiscalReceiptQr | None = None
    duplicate_receipt_id: UUID | None = None
    product_name_suggestions: dict[UUID, str] | None = None


class ReceiptParsingResult(ReceiptParsingReport):
    """Описывает результат разбора с исходным текстом OCR и позициями."""

    raw_ocr_text: str
    items: tuple[ParsedReceiptItem, ...] = ()
