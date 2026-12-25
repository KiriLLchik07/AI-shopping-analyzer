from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image
from sqlalchemy import func, select

from backend.app.main import app
from backend.app.models import Receipt
from backend.app.services.receipt import receipt_pipeline
from backend.app.storage.factory import get_object_storage
from backend.app.workers.jobs import process_receipt
from backend.tests.integration.test_receipts_api import (
    OTHER_USER_PAYLOAD,
    register_and_login,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def receipt_storage(monkeypatch):
    images = {}
    storage = Mock()

    def upload(*, object_key, file, content_type):
        images[object_key] = file.read()
        assert content_type == "image/heif"

    def download(object_key, *, max_bytes):
        data = images[object_key]
        assert len(data) <= max_bytes
        return data

    storage.upload.side_effect = upload
    storage.download.side_effect = download
    storage.delete.side_effect = images.pop
    storage.generate_download_url.return_value = "https://example.test/original.heif"
    monkeypatch.setitem(app.dependency_overrides, get_object_storage, lambda: storage)
    monkeypatch.setattr(receipt_pipeline, "get_object_storage", lambda: storage)
    return images


def test_heif_preview_upload_and_delete(client, db_session, receipt_storage):
    with Image.new("RGB", (72, 48), "white") as image, BytesIO() as output:
        image.save(output, format="HEIF")
        original = output.getvalue()
    files = {"file": ("iphone.HEIC", original, "")}
    assert client.post("/api/receipts/image-preview", files=files).status_code == 401
    register_and_login(client)

    invalid = {"file": ("fake.heic", b"invalid image", "image/heic")}
    assert client.post("/api/receipts/image-preview", files=invalid).status_code == 400
    assert client.post("/api/receipts/upload", files=invalid).status_code == 400
    preview = client.post("/api/receipts/image-preview", files=files)
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/jpeg"
    with Image.open(BytesIO(preview.content)) as image:
        assert image.size == (72, 48)
    assert db_session.scalar(select(func.count()).select_from(Receipt)) == 0
    assert not receipt_storage

    upload = client.post("/api/receipts/upload", files=files)
    assert upload.status_code == 201
    body = upload.json()
    receipt_url = f"/api/receipts/{body['receipt_id']}"
    assert receipt_storage == {body["image_object_key"]: original}
    links = client.get(f"{receipt_url}/image-url").json()
    assert links["image_url"].endswith("original.heif")
    saved = client.get(links["preview_url"])
    assert saved.status_code == 200
    assert saved.headers["cache-control"] == "no-store"
    assert saved.content == preview.content
    assert client.delete(receipt_url).status_code == 204
    assert not receipt_storage


@pytest.mark.ocr
@pytest.mark.parametrize("filename", ["receipt_019.HEIC", "receipt_028.HEIC"])
def test_original_iphone_heic_runs_through_receipt_worker(
    client, receipt_storage, filename
):
    source = Path(__file__).parents[1] / "fixtures/ocr/v2/images_heic" / filename
    if not source.is_file():
        pytest.skip("The private iPhone photo fixture is unavailable")
    original = source.read_bytes()
    files = {"file": (source.name, original, "image/heic")}
    register_and_login(client)
    assert client.post("/api/receipts/image-preview", files=files).status_code == 200
    upload = client.post("/api/receipts/upload", files=files)
    assert upload.status_code == 201
    body = upload.json()
    assert receipt_storage[body["image_object_key"]] == original

    receipt_id = body["receipt_id"]
    process_receipt(receipt_id)
    receipt_url = f"/api/receipts/{receipt_id}"
    receipt = client.get(receipt_url).json()
    assert (receipt["receipt_status"], receipt["processing_status"]) == (
        "needs_review",
        "succeeded",
    )
    assert receipt["raw_ocr_text"].strip()
    preview_url = client.get(f"{receipt_url}/image-url").json()["preview_url"]
    with Image.open(BytesIO(client.get(preview_url).content)) as preview:
        assert preview.format == "JPEG"
        assert preview.height > preview.width

    amounts = {"quantity": "1", "unit_price": "10.00", "total_price": "10.00"}
    if receipt["items"]:
        for item in receipt["items"]:
            edited = client.patch(
                f"{receipt_url}/items/{item['receipt_item_id']}", json=amounts
            )
            assert edited.status_code == 200
    else:
        added = client.post(
            f"{receipt_url}/items", json={"raw_name": "Тестовый товар", **amounts}
        )
        assert added.status_code == 201
    edited = client.patch(
        receipt_url,
        json={
            "purchase_datetime": "2026-03-27T12:00:00Z",
            "total_amount": str(10 * max(1, len(receipt["items"]))),
        },
    )
    assert edited.status_code == 200
    assert client.post(f"{receipt_url}/confirm").status_code == 200
    summary = client.get(
        "/api/analytics/summary",
        params={"date_from": "2026-03-27", "date_to": "2026-03-27", "timezone": "UTC"},
    )
    assert summary.json()["purchase_count"] == 1

    register_and_login(client, OTHER_USER_PAYLOAD)
    assert client.get(preview_url).status_code == 404
