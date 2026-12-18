from typing import BinaryIO, Protocol


class ObjectStorage(Protocol):
    """Описывает контракт чтения, записи и удаления объектов из хранилища."""

    def download(self, object_key: str, *, max_bytes: int) -> bytes:
        """Скачивает объект по ключу с ограничением на число байтов."""

    def upload(self, object_key: str, file: BinaryIO, content_type: str) -> None:
        """Загружает поток по указанному ключу и задаёт его тип содержимого."""

    def delete(self, object_key: str) -> None:
        """Удаляет объект по ключу."""

    def generate_download_url(self, object_key: str, expires_seconds: int) -> str:
        """Формирует временную ссылку для чтения объекта."""

    def is_available(self) -> bool:
        """Проверяет доступность объектного хранилища."""
