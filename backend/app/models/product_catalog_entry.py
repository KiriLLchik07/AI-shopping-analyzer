from uuid import UUID

from sqlalchemy import ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class ProductCatalogEntry(Base):
    """Хранит запись о подтверждённой позиции в общем каталоге товаров."""

    __tablename__ = "product_catalog_entries"
    __table_args__ = (
        Index("ix_product_catalog_entries_alias_store", "alias_key", "store_key"),
    )

    receipt_item_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("receipt_items.receipt_item_id", ondelete="CASCADE"),
        primary_key=True,
    )
    store_key: Mapped[str | None] = mapped_column(String(256))
    alias_key: Mapped[str] = mapped_column(String(256), nullable=False)
    name_key: Mapped[str] = mapped_column(String(256), nullable=False)
