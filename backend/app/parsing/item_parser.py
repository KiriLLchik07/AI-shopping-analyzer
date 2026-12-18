import re
from collections.abc import Mapping
from decimal import Decimal

from backend.app.parsing.confidence import item_ocr_confidence
from backend.app.parsing.formats import (
    CURRENCY,
    DATE,
    PRICE,
    decimal_number,
    money_value,
)
from backend.app.parsing.names import normalize_item_name
from backend.app.parsing.units import UNIT_PATTERN, normalize_unit
from backend.app.schemas.parsing import ParsedReceiptItem

NUMBER = r"-?[0-9]+(?:[.,][0-9]+)?"
UNIT = rf"(?:{UNIT_PATTERN})"
MULTIPLY = r"[*×xх]"
CALCULATION = re.compile(
    rf"(?<![\w.,+\-/])(?P<price>{PRICE})\s*{MULTIPLY}\s*"
    rf"(?P<quantity>{NUMBER})\s*(?P<unit>{UNIT})?\s*=\s*(?P<total>{PRICE})\s*$",
    re.IGNORECASE,
)
QUANTITY_FIRST = re.compile(
    rf"(?<![\w.,/])(?P<quantity>{NUMBER})\s*(?P<unit>{UNIT})\s*{MULTIPLY}\s*"
    rf"(?P<price>{PRICE})\s*=\s*(?P<total>{PRICE})\s*$",
    re.IGNORECASE,
)
CALCULATION_START = re.compile(
    rf"(?<![\w.,+\-/]){PRICE}\s*{MULTIPLY}\s*{NUMBER}\s*(?:{UNIT})?\s*$", re.IGNORECASE
)
TABLE_ROW = re.compile(
    rf"(?P<prices>(?:{PRICE}\s+){{0,3}})(?P<quantity>{NUMBER})\s*"
    rf"(?P<unit>{UNIT})?\s+(?P<total>{PRICE})\s*$",
    re.IGNORECASE,
)
TOTAL_ONLY = re.compile(rf"\s*=\s*(?P<total>{PRICE})\s*$", re.IGNORECASE)
TABLE_HEADER = re.compile(r"ЦЕНА.*КОЛ.?ВО", re.IGNORECASE)
QUANTITY_HEADER = re.compile(r"КОЛ.?ВО", re.IGNORECASE)
HEADER_TRANSLATION = str.maketrans("ABCEHKMOPTХ", "АВСЕНКМОРТХ")
FOOTER = re.compile(
    r"^(?:ИТОГ|НТОГ\b|ИТО\b|ПОДЫТОГ|К\s+ОПЛАТЕ|СУММА\s+К\s+ОПЛАТЕ|(?:Б|В|6)Е[З3]НАЛИЧ|НАЛИЧ|СДАЧА|СКИДКА\s+ПО\s+КАРТЕ)",
    re.IGNORECASE,
)
SERVICE = re.compile(
    r"^(?:ОНЛАЙН|АТОЛ$|КАССОВЫЙ|М?МАГНИТ$|ПЯТ[ЕЁ]РОЧКА$|МАГАЗИН\b|"
    r"ООО\b|АО\b|ПАО\b|ИП\b|НДС\b|СУММА\s+НДС|ИНН\b|ФН\b|ФД\b|ФП\b|"
    r"РН\b|ЗН\b|КАССИР\b|СНО\b|НОМЕР\b|СКАНИРУЙ|ТЫ\s+МОЖЕШЬ|ТЕЛЕФОНА)",
    re.IGNORECASE,
)
PROMOTION = re.compile(
    r"КУПОН|ЦЕННИК|^(?:АКЦИ[ЯИЮЙ]|СКИДК|ПРИ\s+СЛЕДУЮЩ|БОНУС)", re.IGNORECASE
)
TAX_PREFIX = re.compile(r"^НДС\s+[0-9]+%\s*", re.IGNORECASE)
NUMERIC_FRAGMENT = re.compile(
    rf"(?:{PRICE}|{NUMBER}\s*(?:{UNIT})?)(?:\s+(?:{PRICE}|{NUMBER}\s*(?:{UNIT})?))*"
    rf"|{MULTIPLY}\s*{NUMBER}\s*(?:{UNIT})?|[*×xх=]",
    re.IGNORECASE,
)


class ReceiptItemParser:
    """Извлекает товарные позиции из распознанного текста чека."""

    def parse(
        self, raw_text: str, *, line_confidences: Mapping[int, float] | None = None
    ) -> tuple[tuple[ParsedReceiptItem, ...], tuple[str, ...]]:
        """Собирает товарные позиции и предупреждения из строк чека.

        Поддерживает строки с формулами и таблицы с раздельными колонками.
        Использует оценки OCR исходных строк, если они переданы.
        """
        items = []
        warnings = []
        names: list[str] = []
        numbers: list[str] = []
        source_lines: set[int] = set()
        table = False
        header = False
        ambiguous_table = False
        lines = raw_text.splitlines()
        for number, original in enumerate(lines, start=1):
            line = original.strip()
            if not line:
                continue
            if CURRENCY.fullmatch(line):
                continue
            structural = line.upper().translate(HEADER_TRANSLATION)
            if TABLE_HEADER.search(structural):
                table = True
                header = False
                ambiguous_table = False
                names.clear()
                numbers.clear()
                source_lines.clear()
                continue
            if structural.startswith("ЦЕНА"):
                header = True
                continue
            if QUANTITY_HEADER.fullmatch(structural):
                table = True
                header = True
                continue
            if FOOTER.match(structural):
                if header and not items and not numbers:
                    header = False
                    continue
                following = [
                    value.strip() for value in lines[number:] if value.strip()
                ][:4]
                if (
                    not items
                    and not numbers
                    and any(
                        QUANTITY_HEADER.fullmatch(
                            value.upper().translate(HEADER_TRANSLATION)
                        )
                        for value in following
                    )
                ):
                    table = True
                    continue
                if (
                    not items
                    and names
                    and following
                    and CALCULATION_START.fullmatch(following[0])
                ):
                    continue
                break
            row = TAX_PREFIX.sub("", line) if table else line
            if re.match(r"^(?:НДС|НАС)\b", structural) and (row == line or not row):
                continue
            if self._ignored(row.upper().translate(HEADER_TRANSLATION)):
                names.clear()
                numbers.clear()
                source_lines.clear()
                continue
            if ambiguous_table:
                continue
            combined = " ".join([*numbers, row])
            match = self._match(combined, table)
            if match is not None:
                prefix = combined[: match.start()].strip()
                numeric_prefix = "quantity" not in match.groupdict() and (
                    numbers or re.search(MULTIPLY, prefix, re.IGNORECASE)
                )
                if prefix and not numeric_prefix:
                    names.append(prefix)
                source_lines.add(number)
                item, item_warnings = self._item(
                    names, match, number, source_lines, line_confidences
                )
                warnings.extend(item_warnings)
                if item is not None:
                    items.append(item)
                names.clear()
                numbers.clear()
                source_lines.clear()
                header = False
            elif partial := CALCULATION_START.search(combined):
                prefix = combined[: partial.start()].strip()
                if prefix:
                    names.append(prefix)
                numbers = [partial.group()]
                source_lines.add(number)
            elif names and re.search(rf"[0-9].*{MULTIPLY}", row, re.IGNORECASE):
                numbers.append(row)
                source_lines.add(number)
            elif (table or names) and NUMERIC_FRAGMENT.fullmatch(row):
                numbers.append(row)
                source_lines.add(number)
                if len(numbers) > 6:
                    warnings.append(f"Строка {number}: числовые колонки не разобраны.")
                    names.clear()
                    numbers.clear()
                    source_lines.clear()
                    ambiguous_table = table
            elif re.search(r"[а-яёa-z]", row, re.IGNORECASE):
                if numbers:
                    warnings.append(
                        f"Строка {number}: предыдущая товарная строка не разобрана."
                    )
                    names.clear()
                    numbers.clear()
                    source_lines.clear()
                    ambiguous_table = table
                    if table:
                        continue
                names.append(row)
                source_lines.add(number)
            else:
                names.clear()
                numbers.clear()
                source_lines.clear()
        if numbers:
            if (
                table
                and names
                and re.fullmatch(PRICE, numbers[-1], re.IGNORECASE)
                and any(
                    re.search(rf"{NUMBER}\s*{UNIT}", value, re.IGNORECASE)
                    for value in numbers
                )
            ):
                total_match = TOTAL_ONLY.fullmatch("=" + numbers[-1])
                assert total_match is not None
                item, item_warnings = self._item(
                    names, total_match, number, source_lines, line_confidences
                )
                if item is not None:
                    items.append(item)
                warnings.extend(item_warnings)
            warnings.append("Последняя товарная строка разобрана не полностью.")
        if not items:
            warnings.append("Товарные строки не найдены.")
        return tuple(items), tuple(warnings)

    @staticmethod
    def _ignored(line: str) -> bool:
        """Распознаёт реквизиты, рекламу, даты и строки без значимых символов."""
        return (
            SERVICE.match(line) is not None
            or PROMOTION.search(line) is not None
            or not re.search(r"[\w]", line)
            or DATE.search(line) is not None
        )

    @staticmethod
    def _match(line: str, table: bool) -> re.Match | None:
        """Находит формулу, строку таблицы или отдельную сумму позиции."""
        for pattern in (QUANTITY_FIRST, CALCULATION):
            if match := pattern.search(line):
                return match
        if table:
            for start in re.finditer(r"(?<!\S)-?[0-9]", line):
                prefix = line[: start.start()].strip()
                if prefix and NUMERIC_FRAGMENT.fullmatch(prefix):
                    continue
                match = TABLE_ROW.fullmatch(line, start.start())
                if match is not None and (match["unit"] or match["prices"]):
                    return match
        return TOTAL_ONLY.search(line)

    @staticmethod
    def _item(
        names: list[str],
        match: re.Match,
        line_number: int,
        source_lines: set[int],
        line_confidences: Mapping[int, float] | None,
    ) -> tuple[ParsedReceiptItem | None, list[str]]:
        """Собирает позицию из названия и числовых полей и отмечает пропуски."""
        warnings = []
        name = "\n".join(names)
        if not name or not re.search(r"[а-яёa-z]", name, re.IGNORECASE):
            return None, [f"Строка {line_number}: название товара не найдено."]
        if len(name) > 256:
            return None, [f"Строка {line_number}: название товара слишком длинное."]
        groups = match.groupdict()
        quantity = (
            decimal_number(groups["quantity"]) if groups.get("quantity") else None
        )
        if quantity is not None and (
            not 0 < quantity <= Decimal("999999999999.999")
            or quantity != quantity.quantize(Decimal("0.001"))
        ):
            quantity = None
        price = money_value(groups["price"]) if groups.get("price") else None
        if groups.get("prices"):
            price = money_value(re.findall(PRICE, groups["prices"], re.IGNORECASE)[-1])
        total = money_value(groups["total"])
        if price is not None and price > Decimal("9999999999.99"):
            price = None
        if total > Decimal("9999999999.99"):
            total = None
        if quantity is None or price is None or total is None:
            warnings.append(
                f"Строка {line_number}: количество, цена или сумма позиции требуют проверки."
            )
        raw_unit = groups.get("unit")
        unit = normalize_unit(raw_unit)
        if raw_unit is not None and unit is None:
            warnings.append(
                f"Строка {line_number}: единица измерения «{raw_unit}» не распознана; "
                "проверьте её вручную."
            )
        normalized_name = normalize_item_name(name)
        if normalized_name is None:
            warnings.append(
                f"Строка {line_number}: нормализованное название не удалось сохранить; "
                "проверьте название вручную."
            )
        return ParsedReceiptItem(
            raw_name=name,
            normalized_name=normalized_name,
            quantity=quantity,
            unit=unit,
            unit_price=price,
            total_price=total,
            confidence=item_ocr_confidence(source_lines, line_confidences),
        ), warnings
