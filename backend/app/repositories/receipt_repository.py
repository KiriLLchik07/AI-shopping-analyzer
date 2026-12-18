from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.logging import get_correlation_id, normalize_correlation_id
from backend.app.models.enums import ReceiptReviewStatus
from backend.app.models.receipt import Receipt, ReceiptItem


class ReceiptRepository:
    """Читает и изменяет чеки и их позиции в базе данных."""

    def __init__(self, db_session: Session) -> None:
        """Сохраняет сессию для операций с чеками."""
        self.db_session = db_session

    def _build_filters(
        self,
        user_id: UUID,
        date_from: datetime | None,
        date_to: datetime | None,
        store_name: str | None,
        receipt_status: ReceiptReviewStatus | None,
    ):
        """Формирует фильтры чеков по владельцу, дате, магазину и статусу."""
        filters = [Receipt.receipt_user_id == user_id]

        if date_from is not None:
            filters.append(Receipt.purchase_datetime >= date_from)
        if date_to is not None:
            filters.append(Receipt.purchase_datetime < date_to)
        if store_name is not None:
            filters.append(Receipt.store_name.icontains(store_name, autoescape=True))
        if receipt_status is not None:
            filters.append(Receipt.receipt_status == receipt_status)
        return filters

    def get_receipts(
        self,
        user_id: UUID,
        offset: int,
        limit: int,
        date_from: datetime | None,
        date_to: datetime | None,
        store_name: str | None,
        receipt_status: ReceiptReviewStatus | None,
    ) -> list[Receipt]:
        """Возвращает страницу отфильтрованных чеков, начиная с новых."""
        filters = self._build_filters(
            user_id, date_from, date_to, store_name, receipt_status
        )
        query = (
            select(Receipt)
            .where(*filters)
            .order_by(Receipt.created_at.desc(), Receipt.receipt_id.desc())
            .offset(offset)
            .limit(limit)
        )

        receipts = list(self.db_session.scalars(query).all())
        return receipts

    def count_receipts(
        self,
        user_id: UUID,
        date_from: datetime | None,
        date_to: datetime | None,
        store_name: str | None,
        receipt_status: ReceiptReviewStatus | None,
    ) -> int:
        """Подсчитывает чеки пользователя, подходящие под заданные фильтры."""
        filters = self._build_filters(
            user_id=user_id,
            date_from=date_from,
            date_to=date_to,
            store_name=store_name,
            receipt_status=receipt_status,
        )

        query = select(func.count()).select_from(Receipt).where(*filters)

        return self.db_session.scalar(query) or 0

    def get_receipt_by_id(
        self, receipt_id: UUID, user_id: UUID, for_update: bool = False
    ) -> Receipt | None:
        """Ищет чек пользователя и при необходимости блокирует его строку."""
        query = select(Receipt).where(
            Receipt.receipt_id == receipt_id, Receipt.receipt_user_id == user_id
        )

        if for_update:
            query = query.with_for_update().execution_options(populate_existing=True)
        return self.db_session.scalars(query).one_or_none()

    def get_receipt_items(self, receipt_id: UUID) -> list[ReceiptItem]:
        """Загружает актуальные позиции чека в порядке создания."""
        query = (
            select(ReceiptItem)
            .where(ReceiptItem.receipt_id == receipt_id)
            .order_by(ReceiptItem.created_at, ReceiptItem.receipt_item_id)
            .execution_options(populate_existing=True)
        )
        return list(self.db_session.scalars(query))

    def delete_receipt(self, receipt: Receipt) -> None:
        """Удаляет запись чека в текущей транзакции."""
        self.db_session.delete(receipt)
        self.db_session.flush()

    def create_receipt_item(
        self, receipt_id: UUID, item_data: dict[str, object]
    ) -> ReceiptItem:
        """Создаёт позицию с переданными данными для указанного чека."""
        receipt_item = ReceiptItem(receipt_id=receipt_id, **item_data)

        self.db_session.add(receipt_item)
        self.db_session.flush()

        return receipt_item

    def get_receipt_item(
        self,
        receipt_id: UUID,
        receipt_item_id: UUID,
    ) -> ReceiptItem | None:
        """Ищет позицию по идентификатору в пределах указанного чека."""
        query = select(ReceiptItem).where(
            ReceiptItem.receipt_id == receipt_id,
            ReceiptItem.receipt_item_id == receipt_item_id,
        )

        return self.db_session.scalars(query).one_or_none()

    def update_receipt_item(
        self,
        receipt_item: ReceiptItem,
        update_data: dict[str, object],
    ) -> ReceiptItem:
        """Обновляет переданные поля позиции в текущей транзакции."""
        for field, value in update_data.items():
            setattr(receipt_item, field, value)

        self.db_session.flush()
        return receipt_item

    def delete_receipt_item(
        self,
        receipt_item: ReceiptItem,
    ) -> None:
        """Удаляет позицию чека в текущей транзакции."""
        self.db_session.delete(receipt_item)
        self.db_session.flush()

    def create_receipt(
        self, receipt_id: UUID, user_id: UUID, image_object_key: str
    ) -> Receipt:
        """Создаёт чек с владельцем, ключом изображения и идентификатором корреляции."""
        receipt = Receipt(
            receipt_id=receipt_id,
            receipt_user_id=user_id,
            image_object_key=image_object_key,
            ocr_correlation_id=normalize_correlation_id(get_correlation_id()),
        )

        self.db_session.add(receipt)
        self.db_session.flush()

        return receipt
