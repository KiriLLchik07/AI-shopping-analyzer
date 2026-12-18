from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, Integer, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.registration import (
    USER_MAIL_MAX_LENGTH,
    USER_MAIL_PATTERN,
    USER_NAME_MAX_LENGTH,
    USER_SURNAME_MAX_LENGTH,
)
from backend.app.db.base import Base

if TYPE_CHECKING:
    from backend.app.models.llm_report import LlmReport
    from backend.app.models.receipt import Receipt
    from backend.app.models.user_rule import UserRule


class User(Base):
    """Хранит профиль пользователя, хеш пароля и версию сессий."""

    __tablename__ = "users"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid4
    )
    user_name: Mapped[str] = mapped_column(String(USER_NAME_MAX_LENGTH), nullable=False)
    user_surname: Mapped[str] = mapped_column(
        String(USER_SURNAME_MAX_LENGTH), nullable=False
    )
    user_mail: Mapped[str] = mapped_column(
        String(USER_MAIL_MAX_LENGTH), nullable=False, unique=True, index=True
    )
    user_password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    session_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    user_age: Mapped[int | None] = mapped_column(Integer)
    user_country: Mapped[str | None] = mapped_column(String(30))
    user_city: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            f"user_mail ~ '^{USER_MAIL_PATTERN}$'",
            name="user_mail_validation",
        ),
        CheckConstraint("user_age >= 14", name="user_age_validation"),
    )

    receipts: Mapped[list["Receipt"]] = relationship(
        "Receipt",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    llm_reports: Mapped[list["LlmReport"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    rules: Mapped[list["UserRule"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
