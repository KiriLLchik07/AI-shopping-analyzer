from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import (
    MAX_MANUAL_OCR_RUNS,
    ProcessingStatus,
    ReceiptReviewStatus,
)

if TYPE_CHECKING:
    from backend.app.models.user import User


class Receipt(Base):
    """Хранит реквизиты чека, ключ изображения и данные его обработки."""

    __tablename__ = "receipts"

    receipt_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid4
    )
    receipt_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    store_name: Mapped[str | None] = mapped_column(String(100), index=True)
    store_inn: Mapped[str | None] = mapped_column(String(12))
    purchase_datetime: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    total_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    payment_type: Mapped[str | None] = mapped_column(String(30))
    fiscal_drive_number: Mapped[str | None] = mapped_column(String(16))
    fiscal_document_number: Mapped[str | None] = mapped_column(String)
    fiscal_sign: Mapped[str | None] = mapped_column(String)
    image_object_key: Mapped[str] = mapped_column(String(256), nullable=False)
    raw_ocr_text: Mapped[str | None] = mapped_column(Text)
    ocr_confidence: Mapped[float | None] = mapped_column(Float)
    ocr_fragments: Mapped[list[dict[str, str | float]] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    orientation_report: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    parsing_report: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    manually_updated_fields: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )
    receipt_status: Mapped[ReceiptReviewStatus] = mapped_column(
        Enum(
            ReceiptReviewStatus,
            native_enum=False,
            length=16,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
        default=ReceiptReviewStatus.DRAFT,
        server_default=ReceiptReviewStatus.DRAFT.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    processing_result_saved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    processing_error_code: Mapped[str | None] = mapped_column(String(64))
    processing_error_message: Mapped[str | None] = mapped_column(String(512))

    processing_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    items_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    processing_items_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    processing_replace_items: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    user: Mapped["User"] = relationship("User", back_populates="receipts")
    items: Mapped[list["ReceiptItem"]] = relationship(
        back_populates="receipt", cascade="all, delete-orphan", passive_deletes=True
    )

    processing_status: Mapped[ProcessingStatus] = mapped_column(
        Enum(
            ProcessingStatus,
            native_enum=False,
            length=24,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
        default=ProcessingStatus.PENDING_DISPATCH,
        server_default=ProcessingStatus.PENDING_DISPATCH.value,
    )

    ocr_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        index=True,
    )

    manual_ocr_runs: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    automatic_ocr_retries: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    ocr_correlation_id: Mapped[str | None] = mapped_column(String(128))

    @property
    def manual_ocr_attempts_remaining(self) -> int:
        """Вычисляет число оставшихся ручных запусков распознавания."""
        return max(0, MAX_MANUAL_OCR_RUNS - self.manual_ocr_runs)

    __table_args__ = (
        Index("ix_receipts_user_datetime", "receipt_user_id", "purchase_datetime"),
        CheckConstraint("LENGTH(store_inn) <= 12", "store_inn_check"),
        CheckConstraint("total_amount > 0", "total_amount_check"),
        CheckConstraint(
            "ocr_confidence >= 0 AND ocr_confidence <= 1",
            name="receipt_ocr_confidence_range",
        ),
    )


class ReceiptItem(Base):
    """Хранит позицию чека, включая название, количество, цены и категорию."""

    __tablename__ = "receipt_items"

    receipt_item_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid4
    )
    receipt_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("receipts.receipt_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    raw_name: Mapped[str] = mapped_column(String(256), nullable=False)
    normalized_name: Mapped[str | None] = mapped_column(String(256))
    normalized_name_is_manual: Mapped[bool | None] = mapped_column(
        Boolean, default=False
    )
    category_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("categories.category_id", ondelete="SET NULL"),
        index=True,
    )
    suggested_category_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("categories.category_id", ondelete="SET NULL"),
        index=True,
    )
    category_rule_version: Mapped[str | None] = mapped_column(String(64))
    category_source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="automatic", server_default="automatic"
    )
    category_match: Mapped[str | None] = mapped_column(String(256))
    category_input: Mapped[str | None] = mapped_column(Text)
    category_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(15, 3))
    unit: Mapped[str | None] = mapped_column(String(100))
    weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    total_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default="0"
    )
    confidence: Mapped[float | None] = mapped_column(Float)
    is_impulse_candidate: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    category: Mapped["Category | None"] = relationship(
        back_populates="receipt_items",
        foreign_keys=[category_id],
    )

    receipt: Mapped["Receipt"] = relationship(back_populates="items")

    __table_args__ = (
        CheckConstraint("quantity > 0", "quantity_check"),
        CheckConstraint("weight > 0", "weight_check"),
        CheckConstraint("unit_price >= 0", "unit_price_check"),
        CheckConstraint("total_price >= 0", "total_price_check"),
        CheckConstraint("discount_amount >= 0", "discount_amount_check"),
        CheckConstraint(
            "category_source IN ('automatic', 'manual', 'legacy')",
            "category_source_check",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="receipt_item_confidence_range"
        ),
    )


class Category(Base):
    """Хранит название категории товаров и ссылку на родительскую категорию."""

    __tablename__ = "categories"
    category_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid4
    )
    category_name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    parent_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "categories.category_id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    parent: Mapped["Category | None"] = relationship(
        "Category",
        back_populates="children",
        remote_side=[category_id],
    )

    children: Mapped[list["Category"]] = relationship(
        "Category",
        back_populates="parent",
        passive_deletes=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    receipt_items: Mapped[list["ReceiptItem"]] = relationship(
        back_populates="category",
        passive_deletes=True,
        foreign_keys="ReceiptItem.category_id",
    )
