from collections.abc import Sequence

from sqlalchemy.orm import Session

from backend.app.categorization.catalog import (
    DEFAULT_CATEGORIES,
    VISION_CATEGORY_VERSION,
    default_category_id,
)
from backend.app.categorization.classifier import CategorySuggestion, KeywordCategorizer
from backend.app.categorization.normalization import normalize_category_text
from backend.app.repositories.category_repository import CategoryRepository
from backend.app.schemas.items import ReceiptItemData

CATEGORY_NAMES_BY_ID = {default_category_id(name): name for name in DEFAULT_CATEGORIES}


class ReceiptCategorizationService:
    """Подбирает категории для позиций чека и сверяет их со справочником."""

    def __init__(self, session: Session) -> None:
        """Создаёт репозиторий категорий и классификатор по ключевым словам."""
        self.repository = CategoryRepository(session)
        self.categorizer = KeywordCategorizer()

    def suggest_items(
        self, items: Sequence[ReceiptItemData]
    ) -> tuple[ReceiptItemData, ...]:
        """Добавляет предложенные категории и данные сопоставления к позициям."""
        if not items:
            return ()
        suggestions = [self._suggest(item) for item in items]
        ids = {
            name: default_category_id(name)
            for name in {s.category_name for s in suggestions}
        }
        if self.repository.get_existing_ids(tuple(ids.values())) != set(ids.values()):
            raise RuntimeError(
                "Default categories are missing; apply database migrations"
            )
        return tuple(
            item.model_copy(
                update={
                    "suggested_category_id": ids[suggestion.category_name],
                    "category_id": item.category_id
                    if item.category_id is not None
                    else ids[suggestion.category_name],
                    "category_rule_version": suggestion.rule_version,
                    "category_source": "automatic",
                    "category_match": suggestion.matched_rule,
                    "category_input": suggestion.normalized_text,
                    "category_confirmed_at": None,
                }
            )
            for item, suggestion in zip(items, suggestions, strict=True)
        )

    def _suggest(self, item: ReceiptItemData) -> CategorySuggestion:
        """Использует проверенный выбор Qwen или подбирает категорию по правилам."""
        name = item.normalized_name or item.raw_name
        if item.category_rule_version == VISION_CATEGORY_VERSION:
            category = CATEGORY_NAMES_BY_ID.get(item.suggested_category_id)
            if category is not None:
                return CategorySuggestion(
                    category_name=category,
                    rule_version=VISION_CATEGORY_VERSION,
                    normalized_text=normalize_category_text(name),
                )
        return self.categorizer.suggest(name)
