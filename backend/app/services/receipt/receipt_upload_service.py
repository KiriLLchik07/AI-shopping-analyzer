import logging
from io import BytesIO
from typing import BinaryIO
from uuid import UUID, uuid4

from PIL import Image, UnidentifiedImageError
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import image_settings
from backend.app.core.exceptions import (
    InvalidReceiptImageError,
    ReceiptUploadUnavailableError,
    UploadTooLargeError,
)
from backend.app.image_processing.formats import (
    open_receipt_image,
    render_receipt_preview,
    validate_receipt_image,
)
from backend.app.models.object_cleanup_task import ObjectCleanupTask
from backend.app.models.receipt import Receipt
from backend.app.repositories.receipt_repository import ReceiptRepository
from backend.app.storage.exception import ObjectStorageError
from backend.app.storage.interface import ObjectStorage

logger = logging.getLogger(__name__)


class ReceiptUploadService:
    """Принимает фото чека и согласует его загрузку с записью в базе."""

    def __init__(
        self,
        db_session: Session,
        object_storage: ObjectStorage,
        cleanup_session_factory: sessionmaker[Session],
    ) -> None:
        """Сохраняет сессию, объектное хранилище и фабрику сессий для очистки."""
        self.db_session = db_session
        self.object_storage = object_storage
        self.repository = ReceiptRepository(db_session)
        self.cleanup_session_factory = cleanup_session_factory

    def upload(
        self,
        user_id: UUID,
        file: BinaryIO,
    ) -> Receipt:
        """
        Проверяет и загружает фото, затем фиксирует запись чека.

        Регистрирует задачу очистки до загрузки на случай сбоя операции.
        """
        data = self._read_file(file)
        extension, content_type = self._validate_image(data)

        receipt_id = uuid4()
        object_key = f"users/{user_id}/receipts/{receipt_id}/original.{extension}"

        try:
            self._registry_cleanup_task(receipt_id=receipt_id, object_key=object_key)
        except SQLAlchemyError as error:
            self._rollback()
            logger.exception(
                "Failed to register cleanup task for receipt %s",
                receipt_id,
            )

            raise ReceiptUploadUnavailableError() from error

        try:
            receipt = self.repository.create_receipt(
                receipt_id=receipt_id,
                user_id=user_id,
                image_object_key=object_key,
            )
            with BytesIO(data) as stream:
                self.object_storage.upload(
                    object_key=object_key, file=stream, content_type=content_type
                )

            self.db_session.execute(
                delete(ObjectCleanupTask).where(
                    ObjectCleanupTask.receipt_id == receipt_id
                )
            )

            self.db_session.commit()

        except ObjectStorageError as error:
            self._rollback()

            logger.exception(
                "Storage upload failed for receipt %s; cleanup task retained",
                receipt_id,
            )
            raise ReceiptUploadUnavailableError() from error

        except SQLAlchemyError as error:
            self._rollback()

            logger.exception(
                "Database operation failed for receipt %s; "
                "object %s will be reconciled if task remains",
                receipt_id,
                object_key,
            )
            raise ReceiptUploadUnavailableError() from error

        return receipt

    @staticmethod
    def preview(file: BinaryIO) -> bytes:
        """Декодирует снимок для предпросмотра до создания чека."""
        return render_receipt_preview(ReceiptUploadService._read_file(file))

    @staticmethod
    def _read_file(file: BinaryIO) -> bytes:
        """Читает файл с начала и проверяет, что он непустой и укладывается в лимит."""
        file.seek(0)

        data = file.read(image_settings.max_upload_bytes + 1)

        if not data:
            raise InvalidReceiptImageError("Image must not be empty")

        if len(data) > image_settings.max_upload_bytes:
            raise UploadTooLargeError(
                f"Image must not exceed {image_settings.max_upload_bytes} bytes"
            )

        return data

    @staticmethod
    def _validate_image(data: bytes) -> tuple[str, str]:
        """Проверяет формат, размер и целостность однокадрового изображения."""
        try:
            with open_receipt_image(data) as image:
                image_format = image.format
                validate_receipt_image(image)
                image.verify()

            with open_receipt_image(data) as image:
                image.load()

        except (
            UnidentifiedImageError,
            OSError,
            SyntaxError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as error:
            raise InvalidReceiptImageError(
                "File is not a valid image or is corrupted"
            ) from error

        assert image_format is not None
        return image_settings.formats[image_format]

    def _rollback(self) -> None:
        """Откатывает транзакцию загрузки и журналирует ошибку отката."""
        try:
            self.db_session.rollback()
        except SQLAlchemyError:
            logger.exception("Failed to roll back receipt transaction")

    def _delete_object(self, object_key: str) -> None:
        """Удаляет объект из хранилища и журналирует сбой очистки."""
        try:
            self.object_storage.delete(object_key)
        except ObjectStorageError:
            logger.exception("Failed to clean up receipt image %s", object_key)

    def _registry_cleanup_task(self, receipt_id: UUID, object_key: str) -> None:
        """Сохраняет задачу очистки изображения в отдельной транзакции."""
        with self.cleanup_session_factory.begin() as session:
            session.add(ObjectCleanupTask(receipt_id=receipt_id, object_key=object_key))
