import logging
from datetime import datetime, time, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import image_settings
from backend.app.core.exceptions import (
    BusinessRuleError,
    CategoryNotFoundError,
    InvalidReceiptImageError,
    ReceiptDeletionUnavailableError,
    ReceiptImageUnavailableError,
    ReceiptItemNotFoundError,
    ReceiptNotFoundError,
)
from backend.app.image_processing.formats import HEIF_EXTENSIONS, render_receipt_preview
from backend.app.models.object_cleanup_task import ObjectCleanupTask
from backend.app.models.receipt import Receipt, ReceiptItem
from backend.app.parsing.names import normalize_item_name
from backend.app.repositories.category_repository import CategoryRepository
from backend.app.repositories.product_catalog_repository import ProductCatalogRepository
from backend.app.repositories.receipt_repository import ReceiptRepository
from backend.app.schemas.items import ReceiptItemData
from backend.app.schemas.request import (
    ReceiptItemCreateRequest,
    ReceiptItemUpdateRequest,
    ReceiptListParams,
    ReceiptUpdateRequest,
)
from backend.app.services.receipt.object_cleanup_service import cleanup_one
from backend.app.services.receipt.receipt_categorization_service import (
    ReceiptCategorizationService,
)
from backend.app.services.receipt.receipt_review import (
    apply_metadata_edit,
    begin_manual_review,
    confirm,
    record_item_edit,
)
from backend.app.storage.exception import ObjectStorageError
from backend.app.storage.interface import ObjectStorage

logger = logging.getLogger(__name__)


class ReceiptService:
    """Управляет чеками пользователя, их позициями и ручной проверкой."""

    def __init__(self, db_session: Session) -> None:
        """Сохраняет сессию и создаёт репозитории чеков и категорий."""
        self.db_session = db_session
        self.repository = ReceiptRepository(db_session)
        self.category_repository = CategoryRepository(db_session)
        self.product_catalog_repository = ProductCatalogRepository(db_session)

    def get_receipts(
        self, user_id: UUID, params: ReceiptListParams
    ) -> tuple[list[Receipt], int]:
        """Возвращает страницу чеков и общее число записей с учётом фильтров."""
        offset = (params.page - 1) * params.page_size

        zone = ZoneInfo(params.timezone)
        try:
            date_from = (
                datetime.combine(params.date_from, time.min, zone).astimezone(
                    timezone.utc
                )
                if params.date_from
                else None
            )
            date_to = (
                datetime.combine(
                    params.date_to + timedelta(days=1), time.min, zone
                ).astimezone(timezone.utc)
                if params.date_to
                else None
            )
        except OverflowError as error:
            raise BusinessRuleError(
                "Границы периода выходят за допустимый диапазон."
            ) from error

        filters = {
            "date_from": date_from,
            "date_to": date_to,
            "store_name": params.store_name,
            "receipt_status": params.receipt_status,
        }

        receipts = self.repository.get_receipts(
            user_id=user_id,
            offset=offset,
            limit=params.page_size,
            **filters,
        )
        total = self.repository.count_receipts(user_id, **filters)

        return receipts, total

    def get_receipt_by_id(
        self, receipt_id: UUID, user_id: UUID, for_update: bool = False
    ) -> Receipt:
        """Возвращает чек владельца и при необходимости блокирует строку."""
        receipt = self.repository.get_receipt_by_id(
            receipt_id, user_id, for_update=for_update
        )
        if receipt is None:
            raise ReceiptNotFoundError()

        return receipt

    def update_receipt(
        self, payload: ReceiptUpdateRequest, receipt_id: UUID, user_id: UUID
    ) -> Receipt:
        """Сохраняет ручные изменения реквизитов и сбрасывает подтверждение."""
        receipt = self.get_receipt_by_id(receipt_id, user_id, for_update=True)

        update_data = payload.model_dump(exclude_unset=True)

        apply_metadata_edit(receipt, update_data)

        self.db_session.commit()
        self.db_session.refresh(receipt)

        return receipt

    def review_receipt_manually(self, receipt_id: UUID, user_id: UUID) -> Receipt:
        """Переводит чек владельца на ручную проверку после сбоя обработки."""
        receipt = self.get_receipt_by_id(receipt_id, user_id, for_update=True)
        if begin_manual_review(receipt):
            self.db_session.commit()
            self.db_session.refresh(receipt)
        return receipt

    def confirm_receipt(self, receipt_id: UUID, user_id: UUID) -> Receipt:
        """Проверяет чек владельца и сохраняет подтверждение покупки."""
        receipt = self.get_receipt_by_id(receipt_id, user_id, for_update=True)
        items = confirm(receipt, lambda: self.repository.get_receipt_items(receipt_id))
        if items is not None:
            self.product_catalog_repository.replace_entries(receipt, items)
        self.db_session.commit()
        self.db_session.refresh(receipt)
        return receipt

    def delete_receipt(
        self,
        receipt_id: UUID,
        user_id: UUID,
        object_storage: ObjectStorage,
        cleanup_session_factory: sessionmaker[Session],
    ) -> None:
        """Удаляет чек владельца и регистрирует очистку его фотографии."""
        try:
            receipt = self.repository.get_receipt_by_id(
                receipt_id, user_id, for_update=True
            )
            if receipt is None:
                raise ReceiptNotFoundError()

            task = self.db_session.get(ObjectCleanupTask, receipt_id)
            if task is None:
                self.db_session.add(
                    ObjectCleanupTask(
                        receipt_id=receipt_id,
                        object_key=receipt.image_object_key,
                    )
                )

            self.repository.delete_receipt(receipt)
            self.db_session.commit()
        except SQLAlchemyError as error:
            try:
                self.db_session.rollback()
            except SQLAlchemyError:
                logger.exception("Failed to roll back receipt deletion")
            logger.exception("Failed to commit deletion of receipt %s", receipt_id)
            raise ReceiptDeletionUnavailableError() from error

        try:
            cleanup_one(receipt_id, cleanup_session_factory, object_storage)
        except (SQLAlchemyError, ObjectStorageError):
            logger.exception(
                "Receipt %s deleted; image cleanup needs retry", receipt_id
            )

    def create_receipt_item(
        self,
        payload: ReceiptItemCreateRequest,
        receipt_id: UUID,
        user_id: UUID,
    ) -> ReceiptItem:
        """Добавляет позицию, предлагает категорию и учитывает ручной выбор."""
        receipt = self.get_receipt_by_id(
            receipt_id=receipt_id, user_id=user_id, for_update=True
        )

        self._validate_category(payload.category_id)

        item_data = (
            ReceiptCategorizationService(self.db_session)
            .suggest_items((ReceiptItemData.model_validate(payload),))[0]
            .model_dump()
        )
        item_data["normalized_name_is_manual"] = payload.normalized_name is not None
        if "category_id" in payload.model_fields_set:
            item_data["category_id"] = payload.category_id
            item_data["category_confirmed_at"] = datetime.now(timezone.utc)
            item_data["category_source"] = "manual"

        receipt_item = self.repository.create_receipt_item(
            receipt_id=receipt.receipt_id, item_data=item_data
        )

        record_item_edit(receipt)
        self.db_session.commit()
        self.db_session.refresh(receipt_item)

        return receipt_item

    def _get_receipt_item(
        self,
        receipt_id: UUID,
        receipt_item_id: UUID,
        user_id: UUID,
    ) -> tuple[Receipt, ReceiptItem]:
        """Блокирует чек владельца и проверяет принадлежность позиции чеку."""
        receipt = self.get_receipt_by_id(
            receipt_id=receipt_id, user_id=user_id, for_update=True
        )

        receipt_item = self.repository.get_receipt_item(
            receipt_id=receipt.receipt_id,
            receipt_item_id=receipt_item_id,
        )

        if receipt_item is None:
            raise ReceiptItemNotFoundError

        return receipt, receipt_item

    def update_receipt_item(
        self,
        payload: ReceiptItemUpdateRequest,
        receipt_id: UUID,
        receipt_item_id: UUID,
        user_id: UUID,
    ) -> ReceiptItem:
        """
        Обновляет переданные поля позиции и сбрасывает подтверждение.

        При изменении названия пересчитывает предложение категории
        с учётом вручную заданного названия и выбранной категории.
        """
        receipt, receipt_item = self._get_receipt_item(
            receipt_id=receipt_id,
            receipt_item_id=receipt_item_id,
            user_id=user_id,
        )

        update_data = payload.model_dump(exclude_unset=True)

        if "category_id" in update_data and update_data["category_id"] is not None:
            self._validate_category(update_data["category_id"])

        if {"raw_name", "normalized_name"} & update_data.keys():
            if "normalized_name" in update_data:
                is_manual = update_data["normalized_name"] is not None
            else:
                is_manual = receipt_item.normalized_name_is_manual
                if is_manual is None:
                    is_manual = (
                        receipt_item.normalized_name is not None
                        and receipt_item.normalized_name
                        != normalize_item_name(receipt_item.raw_name)
                    )
            if not is_manual and "normalized_name" not in update_data:
                update_data["normalized_name"] = normalize_item_name(
                    update_data.get("raw_name", receipt_item.raw_name)
                )
            candidate = ReceiptItemData.model_validate(receipt_item).model_copy(
                update=update_data
            )
            update_data["normalized_name_is_manual"] = is_manual
            suggestion = ReceiptCategorizationService(self.db_session).suggest_items(
                (candidate,)
            )[0]
            update_data.update(
                suggestion.model_dump(
                    include={
                        "suggested_category_id",
                        "category_rule_version",
                        "category_match",
                        "category_input",
                    }
                )
            )
            legacy_category = (
                receipt_item.category_rule_version is None
                and receipt_item.category_id is not None
            )
            has_manual_category = (
                receipt_item.category_source in {"manual", "legacy"} or legacy_category
            )
            if legacy_category and receipt_item.category_source != "manual":
                update_data["category_source"] = "legacy"
            if "category_id" not in update_data and not has_manual_category:
                update_data["category_id"] = suggestion.suggested_category_id
        if "category_id" in payload.model_fields_set:
            update_data["category_confirmed_at"] = datetime.now(timezone.utc)
            update_data["category_source"] = "manual"

        receipt_item = self.repository.update_receipt_item(
            receipt_item=receipt_item,
            update_data=update_data,
        )

        record_item_edit(receipt)
        self.db_session.commit()
        self.db_session.refresh(receipt_item)

        return receipt_item

    def delete_receipt_item(
        self,
        receipt_id: UUID,
        receipt_item_id: UUID,
        user_id: UUID,
    ) -> None:
        """Удаляет позицию из чека владельца и повышает ревизию позиций."""
        receipt, receipt_item = self._get_receipt_item(
            receipt_id=receipt_id,
            receipt_item_id=receipt_item_id,
            user_id=user_id,
        )

        self.repository.delete_receipt_item(receipt_item)
        record_item_edit(receipt)
        self.db_session.commit()

    def _validate_category(self, category_id: UUID | None) -> None:
        """Проверяет наличие выбранной категории в справочнике, если она задана."""
        if category_id is None:
            return

        category = self.category_repository.get_category_by_id(category_id)

        if category is None:
            raise CategoryNotFoundError

    def get_image_urls(
        self,
        receipt_id: UUID,
        user_id: UUID,
        object_storage: ObjectStorage,
        expires_seconds: int,
    ) -> tuple[str, str | None]:
        """Возвращает владельцу ссылку на оригинал и путь совместимого предпросмотра."""
        receipt = self.get_receipt_by_id(receipt_id=receipt_id, user_id=user_id)
        try:
            original_url = object_storage.generate_download_url(
                object_key=receipt.image_object_key,
                expires_seconds=expires_seconds,
            )
        except ObjectStorageError as error:
            logger.exception(
                "Failed to generate image URL for receipt %s",
                receipt_id,
            )
            raise ReceiptImageUnavailableError() from error
        preview_url = (
            f"/api/receipts/{receipt_id}/image-preview"
            if receipt.image_object_key.endswith(HEIF_EXTENSIONS)
            else None
        )
        return original_url, preview_url

    def get_image_preview(
        self, receipt_id: UUID, user_id: UUID, object_storage: ObjectStorage
    ) -> bytes:
        """Готовит JPEG из закрытого оригинала чека владельца."""
        receipt = self.get_receipt_by_id(receipt_id, user_id)
        try:
            original = object_storage.download(
                receipt.image_object_key, max_bytes=image_settings.max_upload_bytes
            )
            return render_receipt_preview(original)
        except (ObjectStorageError, InvalidReceiptImageError) as error:
            logger.exception(
                "Failed to prepare image preview for receipt %s", receipt_id
            )
            raise ReceiptImageUnavailableError() from error
