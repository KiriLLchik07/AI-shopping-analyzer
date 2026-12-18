from typing import Annotated
from uuid import UUID

from fastapi import Cookie, Depends
from sqlalchemy.orm import Session

from backend.app.core.exceptions import InvalidSessionError, SessionRequiredError
from backend.app.db.session import SessionLocal, get_db
from backend.app.models.user import User
from backend.app.repositories.user_repository import UserRepository
from backend.app.services.auth.session_service import get_session_identity


def get_current_user(
    db_session: Annotated[Session, Depends(get_db)],
    session_id: Annotated[str | None, Cookie()] = None,
) -> User:
    """Возвращает пользователя после проверки сессии и её версии."""
    if session_id is None:
        raise SessionRequiredError

    identity = get_session_identity(session_id)
    if identity is None:
        raise InvalidSessionError

    user = UserRepository(db_session).get_user_by_id(identity.user_id)
    if user is None or user.session_version != identity.version:
        raise InvalidSessionError

    return user


def get_current_user_id(
    session_id: Annotated[str | None, Cookie()] = None,
) -> UUID:
    """Возвращает идентификатор пользователя после проверки сессии."""
    with SessionLocal() as session:
        return get_current_user(db_session=session, session_id=session_id).user_id
