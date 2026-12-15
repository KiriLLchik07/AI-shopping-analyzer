from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BeforeValidator, EmailStr, Field


def validate_timezone_name(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("timezone must be an IANA timezone") from error
    return value


def normalize_email(value: object) -> object:
    if isinstance(value, str):
        return value.strip().casefold()

    return value


def validate_registration_password(password: str):
    if password.isspace():
        raise ValueError("Пароль не может быть пустым!")
    return password


NormalizedEmail = Annotated[
    EmailStr,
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
