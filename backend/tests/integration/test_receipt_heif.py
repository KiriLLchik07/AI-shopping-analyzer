import json
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import zxingcpp
from PIL import Image
from sqlalchemy import func, select

from backend.app.categorization.catalog import (
    VISION_CATEGORY_VERSION,
    default_category_id,
)
from backend.app.image_processing.paddle_orientation import PaddleOrientationDetector
from backend.app.main import app
from backend.app.models import Receipt
from backend.app.ocr.vision_receipt import CategorizedVisionReceipt, QwenReceiptProvider
from backend.app.schemas.orientation import OrientationPrediction
from backend.app.services.receipt import receipt_pipeline, receipt_processing_service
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


def test_qwen_heif_review_to_analytics(client, receipt_storage, monkeypatch, tmp_path):
    monkeypatch.setattr(
        PaddleOrientationDetector,
        "predict",
        lambda self, image: OrientationPrediction(correction_angle=0, confidence=1.0),
    )
    fiscal = "t=20261223T1130&s=100.00&fn=1234567890123456&i=123&fp=456&n=1"
    code = zxingcpp.write_barcode_to_image(
        zxingcpp.create_barcode(fiscal, zxingcpp.QRCode), scale=8
    )
    with Image.fromarray(code).convert("RGB") as image, BytesIO() as output:
        image.save(output, format="HEIF")
        original = output.getvalue()
    answer = CategorizedVisionReceipt(
        store_name="Тестовая сеть",
        purchase_datetime="2026-12-22T11:31",
        total_amount="101.00",
        items=[("Товар клубничн", "*1ШТ.", "100.00", "100.00", "продукты")],
    )

    def handle(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["vision", "completion"]})
        assert json.loads(request.content)["messages"][0]["images"]
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {"role": "assistant", "content": answer.model_dump_json()},
            },
        )

    catalog = tmp_path / "catalog.json"
    catalog.write_text(
        json.dumps(
            {
                "Тестовая сеть": {"Товар клубничн": "Товар клубничный"},
                "Другая сеть": {"Хлеб": "Хлеб пшеничный"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    settings = receipt_pipeline.receipt_vlm_settings.model_copy(
        update={"enabled": True, "qr_weights": tmp_path, "product_dictionary": catalog}
    )
    monkeypatch.setattr(receipt_pipeline, "receipt_vlm_settings", settings)
    monkeypatch.setattr(receipt_processing_service, "receipt_vlm_settings", settings)
    monkeypatch.setattr(
        receipt_pipeline,
        "parsing_settings",
        receipt_pipeline.parsing_settings.model_copy(
            update={"timezone": "Europe/Moscow"}
        ),
    )
    provider = QwenReceiptProvider(settings)
    provider.provider.transport = httpx.MockTransport(handle)
    monkeypatch.setattr(receipt_pipeline, "QwenReceiptProvider", lambda _: provider)
    register_and_login(client)

    def process_upload(image_bytes):
        upload = client.post(
            "/api/receipts/upload",
            files={"file": ("iphone.HEIC", image_bytes, "image/heic")},
        )
        assert upload.status_code == 201
        receipt_id = upload.json()["receipt_id"]
        process_receipt(receipt_id)
        url = f"/api/receipts/{receipt_id}"
        return url, client.get(url).json()

    url, receipt = process_upload(original)
    assert (receipt["receipt_status"], receipt["processing_status"]) == (
        "needs_review",
        "succeeded",
    )
    assert receipt["total_amount"] == "100.00"
    assert receipt["purchase_datetime"].startswith("2026-12-23")
    assert receipt["parsing_report"]["fiscal_qr"]["operation"] == "1"
    item = receipt["items"][0]
    products = str(default_category_id("продукты"))
    assert item["category_id"] == item["suggested_category_id"] == products
    assert item["category_rule_version"] == VISION_CATEGORY_VERSION
    item_id = item["receipt_item_id"]
    suggested = receipt["parsing_report"]["product_name_suggestions"][item_id]
    change = client.patch(f"{url}/items/{item_id}", json={"normalized_name": suggested})
    assert change.status_code == 200
    assert change.json()["raw_name"] == "Товар клубничн"
    assert change.json()["normalized_name"] == "Товар клубничный"
    assert change.json()["category_id"] == products
    manual = str(default_category_id("сладкое"))
    override = client.patch(f"{url}/items/{item_id}", json={"category_id": manual})
    assert override.status_code == 200
    assert override.json()["category_id"] == manual
    assert override.json()["suggested_category_id"] == products
    assert client.post(f"{url}/confirm").status_code == 200
    summary = client.get(
        "/api/analytics/summary",
        params={"date_from": "2026-12-23", "date_to": "2026-12-23", "timezone": "UTC"},
    ).json()
    assert summary["purchase_count"] == 1
    assert summary["total_amount"] == "100.00"

    def distinct_photo(color):
        with Image.fromarray(code).convert("RGB") as image, BytesIO() as output:
            image.paste(color, (0, 0, 10, 10))
            image.save(output, format="HEIF")
            return output.getvalue()

    answer.store_name = "Другая сеть"
    _, duplicate = process_upload(distinct_photo("gray"))
    assert duplicate["parsing_report"]["duplicate_receipt_id"] == receipt["receipt_id"]
    assert list(duplicate["parsing_report"]["product_name_suggestions"].values()) == [
        "Товар клубничный"
    ]

    answer.store_name = None
    _, unknown_store = process_upload(distinct_photo("yellow"))
    assert list(
        unknown_store["parsing_report"]["product_name_suggestions"].values()
    ) == ["Товар клубничный"]

    register_and_login(client, OTHER_USER_PAYLOAD)
    _, other_user = process_upload(original)
    assert other_user["parsing_report"].get("duplicate_receipt_id") is None
    assert list(other_user["parsing_report"]["product_name_suggestions"].values()) == [
        "Товар клубничный"
    ]


@pytest.mark.ocr
@pytest.mark.parametrize("filename", ["receipt_019.HEIC", "receipt_028.HEIC"])
def test_original_iphone_heic_runs_through_receipt_worker(
    client, receipt_storage, filename, monkeypatch
):
    source = Path(__file__).parents[1] / "fixtures/ocr/v2/images_heic" / filename
    if not source.is_file():
        pytest.skip("The private iPhone photo fixture is unavailable")
    monkeypatch.setattr(
        receipt_pipeline,
        "receipt_vlm_settings",
        receipt_pipeline.receipt_vlm_settings.model_copy(update={"enabled": False}),
    )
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
