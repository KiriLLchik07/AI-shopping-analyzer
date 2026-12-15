from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.app.core.config import setting
from backend.app.db.session import engine
from backend.app.models import Receipt, ReceiptItem
from backend.app.models.enums import ProcessingStatus, ReceiptReviewStatus

pytestmark = pytest.mark.integration


@pytest.fixture
def migration_database(monkeypatch):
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
        yield config, migration_engine
    finally:
        migration_engine.dispose()
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))


def test_upgrade_empty_database_to_head(migration_database):
    config, migration_engine = migration_database
    command.upgrade(config, "head")
    with migration_engine.connect() as connection:
        assert MigrationContext.configure(connection).get_current_heads() == tuple(
            ScriptDirectory.from_config(config).get_heads()
        )
        assert connection.scalar(text("SELECT count(*) FROM users")) == 0
        assert connection.scalar(text("SELECT count(*) FROM llm_report_jobs")) == 0
        assert connection.scalar(text("SELECT count(*) FROM receipts")) == 0
        assert connection.scalar(text("SELECT count(*) FROM categories")) > 0


@pytest.mark.parametrize("has_date", [False, True])
def test_upgrade_from_v010_preserves_receipt_data(migration_database, has_date):
    config, migration_engine = migration_database
    purchase_datetime = datetime(2026, 10, 3, tzinfo=UTC) if has_date else None
    confirmed_at = datetime(2026, 10, 4, tzinfo=UTC)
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
                        :purchase_datetime, :confirmed_at, 100.00)
            """),
            {
                "receipt_id": receipt_id,
                "user_id": user_id,
                "image_key": image_key,
                "purchase_datetime": purchase_datetime,
                "confirmed_at": confirmed_at,
            },
        )
        connection.execute(
            text("""
                INSERT INTO receipt_items
                    (receipt_item_id, receipt_id, raw_name, normalized_name, quantity,
                     unit_price, total_price)
                VALUES (:item_id, :receipt_id, 'Молоко', 'Молоко фермерское', 1, 100.00, 100.00)
            """),
            {"item_id": item_id, "receipt_id": receipt_id},
        )

    command.upgrade(config, "head")

    with Session(migration_engine) as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt is not None
        assert receipt.receipt_status == (
            ReceiptReviewStatus.CONFIRMED
            if has_date
            else ReceiptReviewStatus.NEEDS_REVIEW
        )
        assert receipt.processing_status == ProcessingStatus.SUCCEEDED
        assert receipt.purchase_datetime == purchase_datetime
        assert receipt.confirmed_at == (confirmed_at if has_date else None)
        assert receipt.ocr_due_at is None
        assert receipt.image_object_key == image_key
        assert receipt.total_amount == Decimal("100.00")
        assert receipt.ocr_fragments is None
        assert receipt.user.user_id == user_id
        assert receipt.user.session_version == 0

        item = session.get(ReceiptItem, item_id)
        assert item is not None
        assert item.receipt_id == receipt_id
        assert item.raw_name == "Молоко"
        assert item.normalized_name == "Молоко фермерское"
        assert item.normalized_name_is_manual is None
        assert item.total_price == Decimal("100.00")


def test_registration_migration_preserves_existing_user(migration_database):
    config, migration_engine = migration_database
    command.upgrade(config, "49c82d7fa206")
    old_user_id = uuid4()
    insert_user = text("""
        INSERT INTO users
            (user_id, user_name, user_surname, user_mail, user_password_hash)
        VALUES (:user_id, 'Test', 'User', :email, 'test-hash')
    """)
    with migration_engine.begin() as connection:
        connection.execute(
            insert_user, {"user_id": old_user_id, "email": "legacy@example.com"}
        )

    command.upgrade(config, "head")

    long_email = f"{'a' * 64}@{'b' * 63}.{'c' * 63}.{'d' * 57}.com"
    with migration_engine.begin() as connection:
        assert (
            connection.scalar(
                text("SELECT user_mail FROM users WHERE user_id = :user_id"),
                {"user_id": old_user_id},
            )
            == "legacy@example.com"
        )
        connection.execute(insert_user, {"user_id": uuid4(), "email": long_email})


def test_report_queue_migration_preserves_saved_reports(migration_database):
    config, migration_engine = migration_database
    command.upgrade(config, "5c1e95c0ed82")
    owner_id, report_id = uuid4(), uuid4()
    with migration_engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO users
                    (user_id, user_name, user_surname, user_mail, user_password_hash)
                VALUES (:owner, 'Test', 'User', 'legacy-report@example.com', 'test-hash')
            """),
            {"owner": owner_id},
        )
        connection.execute(
            text("""
                INSERT INTO llm_reports
                    (report_id, user_id, period_start, period_end, timezone, input_data,
                     report_data, prompt_version, schema_version, provider_name, model_name)
                VALUES (:id, :owner, '2026-09-01', '2026-09-30', 'UTC', '{}',
                        '{"summary":"Сохранённый отчёт"}', 'monthly-v1',
                        'monthly-report-v1', 'ollama', 'test-model')
            """),
            {"id": report_id, "owner": owner_id},
        )
    command.upgrade(config, "head")
    with migration_engine.connect() as connection:
        assert (
            connection.scalar(
                text(
                    "SELECT report_data ->> 'summary' FROM llm_reports WHERE report_id = :id"
                ),
                {"id": report_id},
            )
            == "Сохранённый отчёт"
        )
        assert connection.scalar(text("SELECT count(*) FROM llm_report_jobs")) == 0
