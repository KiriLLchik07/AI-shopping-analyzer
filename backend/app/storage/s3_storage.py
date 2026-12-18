from typing import Any, BinaryIO

from botocore.exceptions import BotoCoreError, ClientError

from backend.app.storage.exception import ObjectStorageError
from backend.app.storage.interface import ObjectStorage


class S3ObjectStorage(ObjectStorage):
    """Выполняет операции с объектами в S3-совместимом бакете."""

    def __init__(
        self, client: Any, bucket: str, download_client: Any | None = None
    ) -> None:
        """Сохраняет бакет и клиентов для операций и формирования ссылок."""
        self.client = client
        self.bucket = bucket
        self.download_client = (
            download_client if download_client is not None else client
        )

    def download(self, object_key: str, *, max_bytes: int) -> bytes:
        """Скачивает объект порциями, контролирует размер и закрывает поток."""
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=object_key)
            body = response["Body"]
            try:
                if response.get("ContentLength", 0) > max_bytes:
                    raise ObjectStorageError("Object exceeds download size limit")
                chunks = []
                total = 0
                while True:
                    chunk = body.read(min(64 * 1024, max_bytes + 1 - total))
                    if not chunk:
                        return b"".join(chunks)
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > max_bytes:
                        raise ObjectStorageError("Object exceeds download size limit")
            finally:
                body.close()
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Failed to download object") from error

    def upload(self, object_key: str, file: BinaryIO, content_type: str) -> None:
        """Загружает поток в бакет с указанным MIME-типом."""
        try:
            self.client.upload_fileobj(
                file, self.bucket, object_key, ExtraArgs={"ContentType": content_type}
            )
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Failed to upload object") from error

    def delete(self, object_key: str) -> None:
        """Удаляет объект с указанным ключом из бакета."""
        try:
            self.client.delete_object(
                Bucket=self.bucket,
                Key=object_key,
            )
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Failed to delete object") from error

    def generate_download_url(self, object_key: str, expires_seconds: int) -> str:
        """Подписывает временную ссылку для просмотра объекта без кэширования."""
        try:
            return self.download_client.generate_presigned_url(
                ClientMethod="get_object",
                Params={
                    "Bucket": self.bucket,
                    "Key": object_key,
                    "ResponseContentDisposition": "inline",
                    "ResponseCacheControl": "private, no-store",
                },
                ExpiresIn=expires_seconds,
                HttpMethod="GET",
            )
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Failed to generate download URL") from error

    def is_available(self):
        """Проверяет доступ к бакету запросом HeadBucket."""
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return True
        except (BotoCoreError, ClientError):
            return False
