import re
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BeforeValidator, EmailStr, Field, TypeAdapter

from backend.app.core.registration import USER_MAIL_MAX_LENGTH, USER_MAIL_PATTERN

email_adapter = TypeAdapter(EmailStr)


def validate_timezone_name(value: str) -> str:
    """Проверяет, что название соответствует часовому поясу из базы IANA."""
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("timezone must be an IANA timezone") from error
    return value


def normalize_email(value: object) -> object:
    """Убирает краевые пробелы и нормализует регистр адреса электронной почты."""
    if isinstance(value, str):
        return value.strip().casefold()

    return value


def validate_registration_password(password: str):
    """Отклоняет пароль, состоящий только из пробельных символов."""
    if password.isspace():
        raise ValueError("Пароль не может быть пустым!")
    return password


NormalizedEmail = Annotated[
    EmailStr,
    BeforeValidator(normalize_email),
]


def validate_registration_email(value: str) -> str:
    """Проверяет адрес электронной почты и поддерживаемый формат регистрации."""
    email = email_adapter.validate_python(value)
    if re.fullmatch(USER_MAIL_PATTERN, email) is None:
        raise ValueError("Укажите адрес электронной почты в поддерживаемом формате.")
    return email


RegistrationEmail = Annotated[
    str,
    Field(max_length=USER_MAIL_MAX_LENGTH, json_schema_extra={"format": "email"}),
    AfterValidator(validate_registration_email),
    BeforeValidator(normalize_email),
]

RegistrationPassword = Annotated[
    str,
    Field(min_length=12, max_length=128),
    AfterValidator(validate_registration_password),
]

LoginPassword = Annotated[
    str,
    Field(min_length=1, max_length=128),
]
