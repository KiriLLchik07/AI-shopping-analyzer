from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.models.enums import ProcessingStatus, ReceiptReviewStatus
from backend.app.schemas.orientation import OrientationReport
from backend.app.schemas.parsing import ReceiptParsingReport


class UserResponse(BaseModel):
    """Описывает данные профиля, возвращаемые пользователю."""

    user_id: UUID
    user_name: str
    user_surname: str
    user_mail: str
    user_age: int | None
    user_country: str | None
    user_city: str | None
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


# Health сервис


class HealthLiveResponse(BaseModel):
    """Описывает ответ проверки доступности процесса приложения."""

    status: Literal["ok"]


class HealthServicesResponse(BaseModel):
    """Описывает доступность PostgreSQL, Redis и MinIO."""

    postgresql: bool
    redis: bool
    minio: bool


class HealthReadyResponse(BaseModel):
    """Описывает готовность приложения и результаты проверок его сервисов."""

    status: Literal["ok", "unavailable"]
    services: HealthServicesResponse


class ReceiptResponse(BaseModel):
    """Описывает реквизиты чека, результаты распознавания и текущие статусы."""

    receipt_id: UUID
    receipt_user_id: UUID
    store_name: str | None
    store_inn: str | None
    purchase_datetime: datetime | None
    total_amount: Decimal | None
    payment_type: str | None
    fiscal_drive_number: str | None
    fiscal_document_number: str | None
    fiscal_sign: str | None
    image_object_key: str
    raw_ocr_text: str | None
    ocr_confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    orientation_report: OrientationReport | None = None
    parsing_report: ReceiptParsingReport | None = None
    receipt_status: ReceiptReviewStatus
    processing_status: ProcessingStatus
    manual_ocr_attempts_remaining: int
    confirmed_at: datetime | None = None
    processing_error_code: str | None = None
    processing_error_message: str | None = None
    processing_version: int
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ReceiptListResponse(BaseModel):
    """Описывает страницу списка чеков и общее число результатов."""

    items: list[ReceiptResponse]
    page: int
    page_size: int
    total: int
    total_pages: int


class ReceiptItemResponse(BaseModel):
    """Описывает позицию чека, её суммы и сведения о назначении категории."""

    model_config = ConfigDict(from_attributes=True)

    receipt_item_id: UUID
    receipt_id: UUID
    raw_name: str
    normalized_name: str | None
    category_id: UUID | None
    suggested_category_id: UUID | None = None
    category_rule_version: str | None = None
    category_source: Literal["automatic", "manual", "legacy"] = "automatic"
    category_match: str | None = None
    category_input: str | None = None
    category_confirmed_at: datetime | None = None
    quantity: Decimal | None
    unit: str | None
    weight: Decimal | None
    unit_price: Decimal | None
    total_price: Decimal | None
    discount_amount: Decimal
    confidence: float | None = Field(
        default=None,
        ge=0,
        le=1,
        allow_inf_nan=False,
        description="Минимальная оценка OCR-фрагментов позиции; не вероятность правильного парсинга.",
    )
    is_impulse_candidate: bool
    created_at: datetime
    updated_at: datetime


class ReceiptDetailResponse(ReceiptResponse):
    """Описывает данные чека вместе со списком его позиций."""

    items: list[ReceiptItemResponse]


class CategoryResponse(BaseModel):
    """Описывает категорию товаров и ссылку на родительскую категорию."""

    model_config = ConfigDict(from_attributes=True)

    category_id: UUID
    category_name: str
    parent_id: UUID | None


class ReceiptImageUrlResponse(BaseModel):
    """Описывает временную ссылку на фото чека и срок её действия."""

    image_url: str
    expires_in: int
    preview_url: str | None = None


class ReceiptReprocessResponse(BaseModel):
    """Описывает зарегистрированную попытку повторной обработки чека."""

    receipt_id: UUID
    processing_version: int
    job_id: str
