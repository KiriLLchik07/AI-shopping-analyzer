from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.app.core.config import setting
from backend.app.db.session import engine
from backend.app.models import Receipt, ReceiptItem
from backend.app.models.enums import ProcessingStatus, ReceiptReviewStatus

pytestmark = pytest.mark.integration


def test_migration_returns_completed_receipt_without_date_to_review(monkeypatch):
    schema = f"receipt_migration_{uuid4().hex}"
    migration_url = engine.url.update_query_dict({"options": f"-csearch_path={schema}"})
    migration_engine = create_engine(migration_url)
    alembic_url = migration_url.render_as_string(hide_password=False).replace("%", "%%")
    monkeypatch.setattr(setting, "database_url", alembic_url)

    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[2] / "alembic")
    )

    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))

    try:
        command.upgrade(config, "d83021467fc5")
        user_id, receipt_id, item_id = uuid4(), uuid4(), uuid4()
        image_key = "legacy/receipt.jpg"
        with migration_engine.begin() as connection:
            connection.execute(
                text("""
                    INSERT INTO users
                        (user_id, user_name, user_surname, user_mail, user_password_hash)
                    VALUES (:user_id, 'Test', 'Owner', 'legacy@example.com', 'test-hash')
                """),
                {"user_id": user_id},
            )
            connection.execute(
                text("""
                    INSERT INTO receipts
                        (receipt_id, receipt_user_id, image_object_key, status,
                         purchase_datetime, confirmed_at, total_amount)
                    VALUES (:receipt_id, :user_id, :image_key, 'completed',
                            NULL, :confirmed_at, 100.00)
                """),
                {
                    "receipt_id": receipt_id,
                    "user_id": user_id,
                    "image_key": image_key,
                    "confirmed_at": datetime(2026, 10, 4, tzinfo=UTC),
                },
            )
            connection.execute(
                text("""
                    INSERT INTO receipt_items
                        (receipt_item_id, receipt_id, raw_name, quantity,
                         unit_price, total_price)
                    VALUES (:item_id, :receipt_id, 'Молоко', 1, 100.00, 100.00)
                """),
                {"item_id": item_id, "receipt_id": receipt_id},
            )

        command.upgrade(config, "head")

        with Session(migration_engine) as session:
            receipt = session.get(Receipt, receipt_id)
            assert receipt is not None
            assert receipt.receipt_status == ReceiptReviewStatus.NEEDS_REVIEW
            assert receipt.processing_status == ProcessingStatus.SUCCEEDED
            assert receipt.purchase_datetime is None
            assert receipt.confirmed_at is None
            assert receipt.ocr_due_at is None
            assert receipt.image_object_key == image_key
            assert receipt.total_amount == Decimal("100.00")
            assert receipt.ocr_fragments is None

            item = session.get(ReceiptItem, item_id)
            assert item is not None
            assert item.receipt_id == receipt_id
            assert item.raw_name == "Молоко"
            assert item.total_price == Decimal("100.00")
    finally:
        migration_engine.dispose()
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
