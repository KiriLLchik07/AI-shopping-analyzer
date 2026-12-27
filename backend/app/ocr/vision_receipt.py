import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    WithJsonSchema,
)

from backend.app.categorization.catalog import (
    DEFAULT_CATEGORIES,
    FALLBACK_CATEGORY,
    VISION_CATEGORY_VERSION,
    default_category_id,
)
from backend.app.core.config import ReceiptVlmSettings
from backend.app.llm.exceptions import (
    LlmConfigurationError,
    LlmResponseValidationError,
    LlmTimeoutError,
    LlmUnavailableError,
)
from backend.app.llm.ollama_provider import OllamaLlmProvider
from backend.app.ocr.exceptions import OcrConfigurationError, OcrRecognitionError
from backend.app.ocr.interface import OcrProvider
from backend.app.parsing.formats import decimal_number, money_value
from backend.app.parsing.receipt_parser import ReceiptParser
from backend.app.parsing.receipt_qr import read_fiscal_qr
from backend.app.parsing.totals import check_receipt_totals
from backend.app.parsing.units import normalize_unit
from backend.app.schemas.items import ItemAmount, ItemQuantity
from backend.app.schemas.ocr import OcrResult
from backend.app.schemas.parsing import (
    FiscalReceiptQr,
    ParsedReceiptItem,
    ReceiptParsingResult,
)

VISION_PREFIX = "Qwen receipt JSON v1\n"
QUANTITY = re.compile(r"(\*?)\s*([0-9]+(?:[.,][0-9]+)?)\s*([A-Za-zА-Яа-яЁё]+\.?)?")
AMOUNT = TypeAdapter(ItemAmount)
COUNT = TypeAdapter(ItemQuantity)
TextField = Annotated[str, Field(max_length=1024)] | None
CategoryField = Annotated[
    TextField, WithJsonSchema({"enum": [*DEFAULT_CATEGORIES, None]})
]
VisionItem = tuple[TextField, TextField, TextField, TextField]
CategorizedVisionItem = tuple[TextField, TextField, TextField, TextField, CategoryField]
PROMPT = (
    "Распознай кассовый чек по напечатанному тексту. Верни магазин в store_name, "
    "местные дату и время покупки в purchase_datetime в формате YYYY-MM-DDTHH:MM "
    "или с секундами, если они напечатаны, и итог к оплате в total_amount. "
    "В items верни покупки массивами [название как напечатано, количество, цена за единицу, "
    "сумма позиции после скидки, категория]. Цифры в названии оставляй в названии. "
    "Цену за единицу и сумму позиции читай из соответствующих колонок. "
    "Верни каждую покупку один раз, сохраняя повторяющиеся покупки. "
    "Числа возвращай строками. Если поле не читается, верни null. "
    f"Для каждого товара выбери одну категорию по его смыслу из списка: {', '.join(DEFAULT_CATEGORIES)}. "
    "Обычные ингредиенты и свежие продукты относятся к категории «продукты». "
    "Выбирай «прочее», если товар невозможно уверенно отнести ни к одной категории."
)


class VisionReceipt(BaseModel):
    """Описывает компактный ответ Qwen для чека."""

    model_config = ConfigDict(extra="forbid")
    store_name: TextField
    purchase_datetime: TextField
    total_amount: TextField
    items: list[VisionItem | CategorizedVisionItem] = Field(max_length=300)


class CategorizedVisionReceipt(VisionReceipt):
    """Описывает ответ Qwen с категорией в каждой позиции."""

    items: list[CategorizedVisionItem] = Field(max_length=300)


class VisionEvidence(BaseModel):
    """Хранит ответ модели и реквизиты QR для возобновления разбора."""

    model_config = ConfigDict(extra="forbid")
    receipt: VisionReceipt
    fiscal_qr: FiscalReceiptQr | None = None


class VisionUnavailableError(OcrRecognitionError):
    """Описывает временный сбой локального распознавания Qwen."""


class QwenReceiptProvider(OcrProvider):
    """Распознаёт структурированные данные чека локальной моделью Qwen."""

    def __init__(self, config: ReceiptVlmSettings) -> None:
        """Настраивает локальный Ollama и пути для декодирования QR."""
        self.config = config
        self.provider = OllamaLlmProvider(config)

    def recognize(self, image: bytes) -> OcrResult:
        """Сохраняет ответ Qwen и отдельно прочитанный фискальный QR."""
        fiscal = read_fiscal_qr(image, self.config.qr_weights)
        try:
            receipt = self.provider.generate_image(
                image, PROMPT, response_model=CategorizedVisionReceipt
            )
        except LlmConfigurationError:
            raise OcrConfigurationError(
                "Local Qwen receipt model is unavailable"
            ) from None
        except (LlmTimeoutError, LlmUnavailableError):
            raise VisionUnavailableError(
                "Local Qwen request temporarily failed"
            ) from None
        except LlmResponseValidationError:
            raise OcrRecognitionError("Invalid Qwen receipt response") from None
        return OcrResult(
            raw_text=VISION_PREFIX
            + VisionEvidence(receipt=receipt, fiscal_qr=fiscal).model_dump_json()
        )


def _quantity(value: str | None) -> tuple[Decimal | None, str | None]:
    """Принимает звёздочку только перед количеством с известной единицей."""
    text = (value or "").strip()
    match = QUANTITY.fullmatch(text)
    if not match:
        return None, normalize_unit(text)
    prefix, number, unit_text = match.groups()
    unit = normalize_unit(unit_text)
    if (prefix or unit_text) and not unit:
        return None, None
    try:
        return COUNT.validate_python(decimal_number(number)), unit
    except (ValueError, ArithmeticError):
        return None, unit


def _amount(value: str | None) -> Decimal | None:
    """Разбирает сумму с ограничениями рабочего контракта чека."""
    try:
        return AMOUNT.validate_python(money_value(value or ""))
    except (ValueError, ArithmeticError):
        return None


def adapt_vision_receipt(raw: str, parser: ReceiptParser) -> ReceiptParsingResult:
    """Переносит проверенные поля Qwen и QR в обычный контракт разбора."""
    try:
        evidence = VisionEvidence.model_validate_json(raw.removeprefix(VISION_PREFIX))
    except ValidationError:
        raise OcrRecognitionError("Invalid stored Qwen result") from None
    data = evidence.receipt
    qr = evidence.fiscal_qr
    warnings = []
    items = []
    for line, (name, count, price, amount, *category_fields) in enumerate(
        data.items, start=1
    ):
        name = (name or "").strip()
        if not name or len(name) > 256:
            warnings.append(f"Позиция {line}: проверьте название.")
            if not any((count, price, amount)):
                continue
            name = f"Позиция {line} · уточните название"
        quantity, unit = _quantity(count)
        unit_price = _amount(price)
        total_price = _amount(amount)
        for field, value in (
            ("количество", quantity),
            ("цену за единицу", unit_price),
            ("сумму", total_price),
        ):
            if value is None:
                warnings.append(f"Позиция {line}: проверьте {field}.")
        if quantity is not None and unit_price is not None and total_price is not None:
            calculated = (quantity * unit_price).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if abs(calculated - total_price) > parser.total_tolerance:
                warnings.append(
                    f"Позиция {line}: количество × цена = {calculated:.2f} ₽, сумма строки — {total_price:.2f} ₽. Проверьте числа и скидку."
                )
        category = None
        if category_fields:
            proposed = (category_fields[0] or "").strip().casefold()
            category = proposed if proposed in DEFAULT_CATEGORIES else FALLBACK_CATEGORY
        items.append(
            ParsedReceiptItem(
                raw_name=name,
                suggested_category_id=default_category_id(category)
                if category
                else None,
                category_rule_version=VISION_CATEGORY_VERSION if category else None,
                quantity=quantity,
                unit=unit,
                unit_price=unit_price,
                total_price=total_price,
            )
        )

    total = _amount(data.total_amount)
    if total == 0:
        total = None
    stamp = (data.purchase_datetime or "").strip().replace("T", " ", 1)
    moment, date_warnings = parser._datetime([stamp])
    if qr:
        if total is not None and total != qr.total_amount:
            warnings.append(
                f"Итог по фото — {total:.2f} ₽, по QR — {qr.total_amount:.2f} ₽."
            )
        total = qr.total_amount if qr.total_amount > 0 else None
        qr_moment = qr.purchase_datetime
        if moment and moment.replace(
            tzinfo=None, second=0, microsecond=0
        ) != qr_moment.replace(second=0, microsecond=0):
            warnings.append(
                f"Дата и время по фото — {stamp}, по QR — {qr_moment:%d.%m.%Y %H:%M}."
            )
        if (
            moment
            and qr.has_seconds
            and re.search(r"\b\d{2}:\d{2}:\d{2}\b", stamp)
            and moment.second != qr_moment.second
        ):
            warnings.append(
                f"Секунды по фото — {moment.second:02d}, по QR — {qr_moment.second:02d}."
            )
        moment, date_warnings = parser._datetime([qr_moment.isoformat(sep=" ")])
        if qr.operation in {"2", "4"}:
            warnings.append(
                "По QR определён возврат. Проверьте чек вручную, возвраты пока не включаются в расходы."
            )
    if total is None:
        warnings.append("Проверьте итоговую сумму чека.")
    totals, totals_warnings = check_receipt_totals(
        items, total, tolerance=parser.total_tolerance
    )
    store_name = (data.store_name or "").strip()
    return ReceiptParsingResult(
        raw_ocr_text=raw,
        items=tuple(items),
        store_name=store_name[:100] or None,
        purchase_datetime=moment,
        total_amount=total,
        fiscal_qr=qr,
        totals_check=totals,
        warnings=tuple(warnings) + date_warnings + totals_warnings,
    )
