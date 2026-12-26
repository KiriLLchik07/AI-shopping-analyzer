import re
from collections import defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from backend.app.parsing.names import normalize_item_name
from backend.app.repositories.product_catalog_repository import ProductCatalogRepository
from backend.app.schemas.items import ReceiptItemData

MIN_SIMILARITY = 0.88
MIN_MARGIN = 0.04
DIGITS = re.compile(r"\d+(?:[.,]\d+)?")
ARTICLE = re.compile(r"\b(?:артикул|sku)\s*[:№]?\s*([a-z0-9-]{3,32})\b")
BARCODE = re.compile(r"\b(?:штрихкод|ean|gtin)\s*[:№]?\s*([0-9]{8,14})\b")
CATALOG = TypeAdapter(dict[str, dict[str, str]])


@lru_cache(maxsize=4)
def load_product_catalog(path: Path) -> dict[str, dict[str, str]]:
    """Загружает справочник, подготовленный владельцем приложения."""
    catalog = CATALOG.validate_json(path.read_bytes())
    return {
        key: entries
        for store, entries in catalog.items()
        if (key := normalize_item_name(store))
    }


def _find_name(
    name: str, candidates: dict[str, set[str]], *, allow_article: bool = False
) -> str | None:
    """Сопоставляет явно подписанные коды и выбирает однозначное название."""
    source = normalize_item_name(name) or ""
    numbers = DIGITS.findall(source)
    if not source:
        return None
    article = ARTICLE.findall(source)
    barcode = BARCODE.findall(source)
    exact_codes: set[str] = set()
    scores = {}
    for alias, names in candidates.items():
        alias_article = ARTICLE.findall(alias)
        alias_barcode = BARCODE.findall(alias)
        if not allow_article and (article or alias_article):
            continue
        if (barcode and barcode == alias_barcode) or (
            allow_article
            and article
            and article == alias_article
            and (not barcode or not alias_barcode or barcode == alias_barcode)
        ):
            exact_codes.update(target for target in names if 0 < len(target) <= 256)
            continue
        if article != alias_article or barcode != alias_barcode:
            continue
        if DIGITS.findall(alias) != numbers:
            continue
        score = SequenceMatcher(None, source, alias).ratio()
        for target in names:
            if score >= MIN_SIMILARITY and 0 < len(target) <= 256:
                scores[target] = max(score, scores.get(target, 0))
    if exact_codes:
        return exact_codes.pop() if len(exact_codes) == 1 else None
    ranked = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    if not ranked or len(ranked) > 1 and ranked[0][1] - ranked[1][1] < MIN_MARGIN:
        return None
    return ranked[0][0]


def suggest_product_names(
    repository: ProductCatalogRepository,
    receipt_id: UUID,
    items: tuple[ReceiptItemData, ...],
    store: str | None,
    catalog_path: Path | None,
) -> dict[int, str]:
    """Ищет подсказки сначала по сети, затем по всему общему каталогу."""
    if not items:
        return {}
    store_key = normalize_item_name(store or "")
    aliases = [normalize_item_name(item.raw_name) or item.raw_name for item in items]
    same_store = (
        repository.find_matches(receipt_id, set(aliases), store_key)
        if store_key
        else {}
    )
    catalog = {}
    if catalog_path is not None and store_key:
        try:
            catalog = load_product_catalog(catalog_path).get(store_key, {})
        except (OSError, ValidationError):
            catalog = {}
    chain_entries: dict[str, set[str]] = defaultdict(set)
    for name, result in catalog.items():
        chain_entries[normalize_item_name(name) or ""].add(result)

    for item, alias in zip(items, aliases, strict=True):
        if alias not in same_store and chain_entries:
            candidate = _find_name(item.raw_name, chain_entries, allow_article=True)
            if candidate is not None:
                same_store[alias] = candidate
    shared = repository.find_matches(receipt_id, set(aliases) - same_store.keys())
    matches = same_store | shared
    suggestions = {}
    for index, alias in enumerate(aliases):
        candidate = matches.get(alias)
        if candidate is not None and normalize_item_name(candidate) != alias:
            suggestions[index] = candidate
    return suggestions
