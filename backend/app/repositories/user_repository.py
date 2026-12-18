from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.user import User
from backend.app.schemas.request import UserRegisterRequest


class UserRepository:
    """Читает и создаёт записи пользователей в базе данных."""

    def __init__(self, db_session: Session) -> None:
        """Сохраняет сессию для операций с пользователями."""
        self.db_session = db_session

    def get_user_by_email(self, user_mail: str) -> User | None:
        """Ищет пользователя по адресу электронной почты."""
        query = select(User).where(User.user_mail == user_mail)
        return self.db_session.scalars(query).first()

    def register_user(self, payload: UserRegisterRequest, password_hash: str) -> User:
        """Создаёт пользователя с переданным хешем пароля в текущей транзакции."""
        user = User(
            user_name=payload.user_name,
            user_surname=payload.user_surname,
            user_mail=payload.user_mail,
            user_password_hash=password_hash,
        )

        self.db_session.add(user)
        self.db_session.flush()
        return user

    def get_user_by_id(self, user_id: UUID, *, for_update: bool = False) -> User | None:
        """Ищет пользователя по идентификатору и при необходимости блокирует строку."""
        return self.db_session.get(
            User, user_id, with_for_update=for_update, populate_existing=for_update
        )
