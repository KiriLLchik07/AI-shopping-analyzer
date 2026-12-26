from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, distinct, func, select
from sqlalchemy.orm import Session

from backend.app.models import ProductCatalogEntry, Receipt, ReceiptItem
from backend.app.models.enums import ReceiptReviewStatus
from backend.app.parsing.names import normalize_item_name


class ProductCatalogRepository:
    """Читает и обновляет записи общего каталога товаров."""

    def __init__(self, db_session: Session) -> None:
        """Сохраняет сессию для операций с записями каталога."""
        self.db_session = db_session

    def replace_entries(self, receipt: Receipt, items: Sequence[ReceiptItem]) -> None:
        """Заменяет записи каталога для указанных позиций чека."""
        if not items:
            return
        self.db_session.execute(
            delete(ProductCatalogEntry).where(
                ProductCatalogEntry.receipt_item_id.in_(
                    [item.receipt_item_id for item in items]
                )
            )
        )
        store_key = normalize_item_name(receipt.store_name or "")
        for item in items:
            name = item.normalized_name or item.raw_name
            self.db_session.add(
                ProductCatalogEntry(
                    receipt_item_id=item.receipt_item_id,
                    store_key=store_key,
                    alias_key=normalize_item_name(item.raw_name) or item.raw_name,
                    name_key=normalize_item_name(name) or name,
                )
            )

    def find_matches(
        self, receipt_id: UUID, aliases: set[str], store_key: str | None = None
    ) -> dict[str, str | None]:
        """Возвращает совпадения каталога и отмечает неоднозначные названия."""
        if not aliases:
            return {}

        entry = ProductCatalogEntry
        query = (
            select(
                entry.alias_key,
                func.min(
                    func.coalesce(ReceiptItem.normalized_name, ReceiptItem.raw_name)
                ),
                func.count(distinct(entry.name_key)),
            )
            .join(ReceiptItem, ReceiptItem.receipt_item_id == entry.receipt_item_id)
            .join(Receipt, Receipt.receipt_id == ReceiptItem.receipt_id)
            .where(
                entry.alias_key.in_(aliases),
                Receipt.receipt_id != receipt_id,
                Receipt.receipt_status == ReceiptReviewStatus.CONFIRMED,
                Receipt.confirmed_at.is_not(None),
            )
            .group_by(entry.alias_key)
        )
        if store_key is not None:
            query = query.where(entry.store_key == store_key)
        return {
            alias: name if variants == 1 else None
            for alias, name, variants in self.db_session.execute(query)
        }
