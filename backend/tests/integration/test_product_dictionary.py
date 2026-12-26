from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from backend.app.api.dependencies.auth import get_current_user
from backend.app.db.session import SessionLocal
from backend.app.main import app
from backend.app.models import ProductCatalogEntry, Receipt, ReceiptItem, User
from backend.app.models.enums import ProcessingStatus, ReceiptReviewStatus
from backend.app.repositories.product_catalog_repository import ProductCatalogRepository
from backend.app.schemas.items import ReceiptItemData
from backend.app.services.receipt.product_dictionary import suggest_product_names

pytestmark = pytest.mark.integration
STORE = "Тестовая сеть"
ALIAS = "ПЕЧ ЯБЛ 200Г"
NAME = "Печенье яблочное 200 г"


@pytest.fixture
def dictionary_receipts(client, monkeypatch):
    with SessionLocal.begin() as session:
        users = [
            User(
                user_name="Dictionary",
                user_surname="Test",
                user_mail=f"{uuid4()}@example.com",
                user_password_hash="test-hash",
            )
            for _ in range(2)
        ]
        session.add_all(users)
        session.flush()
        user_ids = [user.user_id for user in users]

    def create_receipt(owner, name, *, store=STORE, extra=False):
        user_id = user_ids[owner]
        with SessionLocal.begin() as session:
            receipt = Receipt(
                receipt_user_id=user_id,
                image_object_key=f"test/{uuid4()}.jpg",
                receipt_status=ReceiptReviewStatus.NEEDS_REVIEW,
                processing_status=ProcessingStatus.SUCCEEDED,
                store_name=store,
                purchase_datetime=datetime(2026, 12, 26, 12, tzinfo=UTC),
                total_amount=200 if extra else 100,
            )
            item = ReceiptItem(
                receipt=receipt,
                raw_name=ALIAS,
                quantity=1,
                unit_price=100,
                total_price=100,
            )
            session.add(item)
            if extra:
                session.add(
                    ReceiptItem(
                        receipt=receipt,
                        raw_name="Хлеб",
                        quantity=1,
                        unit_price=100,
                        total_price=100,
                    )
                )
            session.flush()
            receipt_id, item_id = receipt.receipt_id, item.receipt_item_id
        url = f"/api/receipts/{receipt_id}"

        def as_owner():
            return User(user_id=user_id)

        monkeypatch.setitem(app.dependency_overrides, get_current_user, as_owner)
        if name is not None:
            assert (
                client.patch(
                    f"{url}/items/{item_id}", json={"normalized_name": name}
                ).status_code
                == 200
            )
        return url

    def lookup(store=STORE, *, alias=ALIAS):
        with SessionLocal() as session:
            return suggest_product_names(
                ProductCatalogRepository(session),
                uuid4(),
                (ReceiptItemData(raw_name=alias),),
                store,
                None,
            ).get(0)

    return create_receipt, lookup


def test_first_confirmation_adds_every_position_to_the_shared_catalog(
    client, dictionary_receipts
):
    create, lookup = dictionary_receipts
    first = create(0, NAME, extra=True)
    assert lookup() is None
    assert client.post(f"{first}/confirm").status_code == 200
    assert client.post(f"{first}/confirm").status_code == 200
    assert lookup() == NAME
    assert lookup("Другая сеть") == NAME
    assert lookup(None) == NAME
    assert lookup(alias="ПЕЧ ЯБЛ 300Г") is None
    with SessionLocal() as session:
        rows = session.execute(
            select(ProductCatalogEntry.alias_key, ProductCatalogEntry.name_key)
        ).all()
        assert sorted(rows) == [("печ ябл 200г", NAME.lower()), ("хлеб", "хлеб")]


def test_catalog_uses_network_before_global_and_skips_conflicts(
    client, dictionary_receipts
):
    create, lookup = dictionary_receipts
    first = create(0, NAME, store=" ТЕСТОВАЯ   СЕТЬ ")
    assert client.post(f"{first}/confirm").status_code == 200
    other_name = "Печенье с яблочной начинкой 200 г"
    second = create(1, other_name, store="Другая сеть")
    assert client.post(f"{second}/confirm").status_code == 200
    assert lookup() == NAME
    assert lookup("Другая сеть") == other_name
    assert lookup(None) is None
    assert lookup("Новая сеть") is None

    conflict = create(1, other_name)
    assert client.post(f"{conflict}/confirm").status_code == 200
    assert lookup() is None


def test_catalog_includes_receipts_without_a_store_and_respects_new_review(
    client, dictionary_receipts
):
    create, lookup = dictionary_receipts
    url = create(0, NAME, store=None)
    assert client.post(f"{url}/confirm").status_code == 200
    assert lookup() == NAME
    assert lookup(None) == NAME
    with SessionLocal() as session:
        assert (
            session.scalar(select(func.count()).select_from(ProductCatalogEntry)) == 1
        )
        assert session.scalar(select(ProductCatalogEntry)).store_key is None

    assert client.patch(url, json={"store_name": STORE}).status_code == 200
    assert lookup() is None
    assert client.post(f"{url}/confirm").status_code == 200
    assert lookup() == NAME
    with SessionLocal() as session:
        assert (
            session.scalar(select(func.count()).select_from(ProductCatalogEntry)) == 1
        )
        assert session.scalar(select(ProductCatalogEntry)).store_key == STORE.lower()
