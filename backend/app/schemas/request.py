from datetime import date
from decimal import Decimal
from typing import Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from backend.app.core.registration import USER_NAME_MAX_LENGTH, USER_SURNAME_MAX_LENGTH
from backend.app.models.enums import ReceiptReviewStatus
from backend.app.schemas.items import ItemAmount, ItemQuantity
from backend.app.schemas.validation import (
    LoginPassword,
    NormalizedEmail,
    RegistrationEmail,
    RegistrationPassword,
    validate_timezone_name,
)


class UserLoginRequest(BaseModel):
    """Описывает почту и пароль для входа в аккаунт."""

    user_mail: NormalizedEmail
    user_password: LoginPassword


class UserRegisterRequest(BaseModel):
    """Описывает имя, фамилию, почту и пароль для регистрации."""

    user_name: str = Field(max_length=USER_NAME_MAX_LENGTH)
    user_surname: str = Field(max_length=USER_SURNAME_MAX_LENGTH)
    user_mail: RegistrationEmail
    user_password: RegistrationPassword


class ChangePasswordRequest(BaseModel):
    """Описывает текущий и новый пароли пользователя."""

    current_password: LoginPassword
    new_password: RegistrationPassword


class ReceiptListParams(BaseModel):
    """Описывает пагинацию, часовой пояс и фильтры списка чеков."""

    model_config = ConfigDict(extra="forbid")

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    date_from: date | None = None
    date_to: date | None = None
    timezone: str = Field(default="UTC", min_length=1, max_length=100)
    store_name: str | None = Field(default=None, min_length=1, max_length=100)
    receipt_status: ReceiptReviewStatus | None = None

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Проверяет часовой пояс для фильтрации чеков по датам."""
        return validate_timezone_name(value)

    @model_validator(mode="after")
    def validate_date_range(self) -> Self:
        """Проверяет, что начальная дата не позже конечной, если заданы обе."""
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ValueError("date_from must not be later then date_to")

        return self


class ReceiptUpdateRequest(BaseModel):
    """Описывает поля для частичного обновления реквизитов чека."""

    model_config = ConfigDict(extra="forbid")

    store_name: str | None = Field(default=None, min_length=1, max_length=100)
    store_inn: str | None = Field(default=None, max_length=12)
    purchase_datetime: AwareDatetime | None = None
    total_amount: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2, allow_inf_nan=False
    )
    payment_type: str | None = Field(default=None, max_length=30)
    fiscal_drive_number: str | None = Field(default=None, max_length=16)
    fiscal_document_number: str | None = None
    fiscal_sign: str | None = None

    @field_validator("store_name", mode="before")
    @classmethod
    def strip_store_name(cls, value: object) -> object:
        """Убирает пробелы по краям названия магазина."""
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_not_empty(self) -> Self:
        """Проверяет, что передано хотя бы одно поле для обновления."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")

        return self


class ReceiptItemCreateRequest(BaseModel):
    """Описывает данные для добавления позиции в чек."""

    model_config = ConfigDict(extra="forbid")

    raw_name: str = Field(min_length=1, max_length=256)
    normalized_name: str | None = Field(default=None, min_length=1, max_length=256)
    category_id: UUID | None = None
    quantity: ItemQuantity
    unit: str | None = Field(default=None, max_length=100)
    weight: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2, allow_inf_nan=False
    )
    unit_price: ItemAmount | None = Field(
        default=None, description="Конечная цена за единицу после скидок."
    )
    total_price: ItemAmount | None = Field(
        default=None, description="Конечная сумма позиции после скидок."
    )
    discount_amount: ItemAmount = Decimal("0.00")
    confidence: float | None = Field(default=None, ge=0, le=1)
    is_impulse_candidate: bool = False

    @field_validator("raw_name", "normalized_name", mode="before")
    @classmethod
    def strip_item_name(cls, value: object) -> object:
        """Убирает пробелы по краям исходного и нормализованного названий."""
        return value.strip() if isinstance(value, str) else value


class ReceiptItemUpdateRequest(BaseModel):
    """Описывает поля для частичного обновления позиции чека."""

    model_config = ConfigDict(extra="forbid")

    raw_name: str | None = Field(default=None, min_length=1, max_length=256)
    normalized_name: str | None = Field(default=None, min_length=1, max_length=256)
    category_id: UUID | None = None
    quantity: ItemQuantity | None = None
    unit: str | None = Field(default=None, max_length=100)
    weight: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2, allow_inf_nan=False
    )
    unit_price: ItemAmount | None = Field(
        default=None, description="Конечная цена за единицу после скидок."
    )
    total_price: ItemAmount | None = Field(
        default=None, description="Конечная сумма позиции после скидок."
    )
    discount_amount: ItemAmount | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    is_impulse_candidate: bool | None = None

    @field_validator("raw_name", "normalized_name", mode="before")
    @classmethod
    def strip_item_name(cls, value: object) -> object:
        """Убирает пробелы по краям переданных названий позиции."""
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_update(self) -> Self:
        """Проверяет наличие полей и запрещает null там, где он недопустим."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")

        non_nullable_fields = {
            "raw_name",
            "quantity",
            "discount_amount",
            "is_impulse_candidate",
        }

        for field in non_nullable_fields:
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")

        return self


class ReceiptReprocessRequest(BaseModel):
    """Описывает разрешение на замену позиций при повторном распознавании."""

    model_config = ConfigDict(extra="forbid")

    replace_items: bool = Field(default=False, strict=True)
