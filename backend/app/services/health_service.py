from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.config import setting
from backend.app.db.session import engine
from backend.app.storage.interface import ObjectStorage


class HealthService:
    """Проверяет доступность базы данных, Redis и объектного хранилища."""

    def __init__(self, object_storage: ObjectStorage) -> None:
        """Сохраняет объектное хранилище и создаёт клиент Redis."""
        self.object_storage = object_storage
        self.redis_client = Redis.from_url(setting.redis_url)

    def check_ready(self) -> dict[str, bool]:
        """Возвращает результат проверки каждого зависимого сервиса."""
        checks = {
            "postgresql": self._check_postgres(),
            "minio": self._check_minio(),
            "redis": self._check_redis(),
        }
        return checks

    def _check_postgres(self) -> bool:
        """Проверяет выполнение простого запроса к PostgreSQL."""
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError:
            return False

    def _check_minio(self) -> bool:
        """Проверяет доступность бакета объектного хранилища."""
        return self.object_storage.is_available()

    def _check_redis(self) -> bool:
        """Проверяет ответ Redis на команду PING."""
        try:
            return self.redis_client.ping()
        except RedisError:
            return False
