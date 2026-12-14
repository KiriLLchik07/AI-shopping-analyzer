import hashlib
import secrets
from typing import NamedTuple
from uuid import UUID

from backend.app.core.config import setting
from backend.app.db.redis_client import redis_client


class SessionIdentity(NamedTuple):
    user_id: UUID
    version: int


def _session_key(session_id: str) -> str:
    session_hash = hashlib.sha256(session_id.encode()).hexdigest()
    return f"auth_session:{session_hash}"


def _user_sessions_key(user_id: UUID | str) -> str:
    return f"auth_user_sessions:{user_id}"


def create_session(user_id: UUID, version: int) -> str:
    session_id = secrets.token_urlsafe(32)
    session_key = _session_key(session_id)
    user_session_key = _user_sessions_key(user_id)

    with redis_client.pipeline(transaction=True) as pipeline:
        pipeline.set(
            session_key, f"{user_id}:{version}", ex=setting.session_ttl_seconds
        )
        pipeline.sadd(user_session_key, session_key)
        pipeline.expire(user_session_key, setting.session_ttl_seconds)
        pipeline.execute()

    return session_id


def get_session_identity(session_id: str) -> SessionIdentity | None:
    value = redis_client.get(_session_key(session_id))
    if value is None:
        return None
    user_id, separator, version = value.partition(":")
    try:
        return SessionIdentity(UUID(user_id), int(version) if separator else 0)
    except ValueError:
        return None


def delete_session(session_id: str) -> None:
    session_key = _session_key(session_id)
    identity = get_session_identity(session_id)

    with redis_client.pipeline(transaction=True) as pipeline:
        pipeline.delete(session_key)

        if identity is not None:
            pipeline.srem(_user_sessions_key(identity.user_id), session_key)

        pipeline.execute()


def delete_all_user_sessions(user_id: UUID) -> None:
    user_sessions_key = _user_sessions_key(user_id)
    session_keys = redis_client.smembers(user_sessions_key)

    with redis_client.pipeline(transaction=True) as pipeline:
        if session_keys:
            pipeline.delete(*session_keys)

        pipeline.delete(user_sessions_key)
        pipeline.execute()
