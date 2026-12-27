import json
from decimal import Decimal

import httpx
import pytest

from backend.app.categorization.catalog import (
    DEFAULT_CATEGORIES,
    VISION_CATEGORY_VERSION,
    default_category_id,
)
from backend.app.core.config import ReceiptVlmSettings
from backend.app.llm.exceptions import LlmConfigurationError, LlmTimeoutError
from backend.app.llm.ollama_provider import OllamaLlmProvider
from backend.app.ocr.vision_receipt import (
    VISION_PREFIX,
    CategorizedVisionReceipt,
    VisionEvidence,
    VisionReceipt,
    adapt_vision_receipt,
)
from backend.app.parsing.receipt_parser import ReceiptParser
from backend.app.parsing.receipt_qr import parse_fiscal_qr, read_fiscal_qr
from backend.app.services.receipt.product_dictionary import _find_name

QR = "t=20261223T1130&s=196.85&fn=1234567890123456&i=123&fp=456&n=1"


def test_vision_receipt_keeps_valid_fields_and_checks_qr():
    model = VisionReceipt(
        store_name="Тестовый магазин",
        purchase_datetime="2026-12-22T11:31",
        total_amount="196.00",
        items=[
            ("Молоко 2,5%", "*1ШТ.", "100.00", "100.00"),
            ("Яблоки", "*0.937КГ", "100.00", "96.85"),
            ("Хлеб", "*1", "не видно", "50.00"),
            ("Печенье", "*1XYZ", "50.00", "50.00"),
        ],
    )
    raw = (
        VISION_PREFIX
        + VisionEvidence(receipt=model, fiscal_qr=parse_fiscal_qr(QR)).model_dump_json()
    )
    parsed = adapt_vision_receipt(raw, ReceiptParser("Europe/Moscow"))

    assert parsed.purchase_datetime.isoformat() == "2026-12-23T11:30:00+03:00"
    assert parsed.total_amount == Decimal("196.85")
    assert [(item.quantity, item.unit) for item in parsed.items] == [
        (Decimal(1), "шт"),
        (Decimal("0.937"), "кг"),
        (None, None),
        (None, None),
    ]
    assert parsed.items[0].raw_name == "Молоко 2,5%"
    assert parsed.items[0].suggested_category_id is None
    assert parsed.items[2].total_price == Decimal("50.00")
    assert any("Позиция 2: количество × цена" in warning for warning in parsed.warnings)
    assert any(
        "Позиция 3: проверьте цену за единицу" in warning for warning in parsed.warnings
    )
    assert any("Дата и время по фото" in warning for warning in parsed.warnings)
    assert any("Итог по фото" in warning for warning in parsed.warnings)


def test_vision_receipt_keeps_positions_and_validates_model_categories():
    model = CategorizedVisionReceipt(
        store_name=None,
        purchase_datetime=None,
        total_amount="300.00",
        items=[
            ("Перец красный", "1", "100.00", "100.00", "продукты"),
            ("Неясная позиция", "1", "100.00", "100.00", "несуществующая категория"),
            ("Позиция без категории", "1", "100.00", "100.00", None),
        ],
    )
    schema = CategorizedVisionReceipt.model_json_schema()
    assert schema["properties"]["items"]["items"]["prefixItems"][-1]["enum"] == [
        *DEFAULT_CATEGORIES,
        None,
    ]
    raw = VISION_PREFIX + VisionEvidence(receipt=model).model_dump_json()
    parsed = adapt_vision_receipt(raw, ReceiptParser())
    assert [item.suggested_category_id for item in parsed.items] == [
        default_category_id(name) for name in ("продукты", "прочее", "прочее")
    ]
    assert all(
        item.category_rule_version == VISION_CATEGORY_VERSION for item in parsed.items
    )
    assert all(item.total_price == Decimal("100.00") for item in parsed.items)


@pytest.mark.parametrize("fiscal_amount", [None, "0.00"])
def test_vision_receipt_treats_zero_qr_total_as_missing(fiscal_amount):
    model = VisionReceipt(
        store_name=None, purchase_datetime=None, total_amount="100.00", items=[]
    )
    qr = (
        parse_fiscal_qr(QR.replace("196.85", fiscal_amount))
        if fiscal_amount is not None
        else None
    )
    raw = VISION_PREFIX + VisionEvidence(receipt=model, fiscal_qr=qr).model_dump_json()
    parsed = adapt_vision_receipt(raw, ReceiptParser())
    assert parsed.total_amount == (Decimal("100.00") if qr is None else None)


def test_fiscal_qr_reads_generated_code_and_rejects_non_fiscal_data(tmp_path):
    from io import BytesIO

    import zxingcpp
    from PIL import Image

    image = zxingcpp.write_barcode_to_image(
        zxingcpp.create_barcode(QR, zxingcpp.QRCode), scale=5
    )
    with BytesIO() as buffer:
        Image.fromarray(image).save(buffer, "PNG")
        fiscal = read_fiscal_qr(buffer.getvalue(), tmp_path)
    assert fiscal == parse_fiscal_qr(QR)
    assert fiscal.purchase_datetime.isoformat() == "2026-12-23T11:30:00"
    assert parse_fiscal_qr("https://example.com/?" + QR) is None
    assert parse_fiscal_qr(QR.replace("T1130", "T2560")) is None
    assert parse_fiscal_qr(QR + "&i=5") is None


def test_dictionary_distinguishes_store_article_barcode_and_package_size():
    chain_entries = {
        "артикул 12345678": {"Товар из справочника сети"},
        "штрихкод 12345678": {"Товар по штрихкоду"},
        "молоко клубничное 200 мл": {"Молоко клубничное 200 мл"},
    }
    assert _find_name("Товар АРТИКУЛ: 12345678", chain_entries, allow_article=True) == (
        "Товар из справочника сети"
    )
    assert _find_name("Товар артикул 12345678", chain_entries) is None
    assert _find_name("Товар EAN 12345678", chain_entries) == "Товар по штрихкоду"
    assert (
        _find_name("молоко клубничное 300 мл", chain_entries, allow_article=True)
        is None
    )


@pytest.mark.parametrize(
    "response", [{"remote_host": "ollama.com"}, {"capabilities": ["completion"]}]
)
def test_image_never_sent_to_remote_or_non_vision_model(response):
    def handle(request):
        assert request.url.path == "/api/show"
        assert b"images" not in request.content
        return httpx.Response(
            200, json={"capabilities": ["vision", "completion"], **response}
        )

    provider = OllamaLlmProvider(
        ReceiptVlmSettings(), transport=httpx.MockTransport(handle)
    )
    with pytest.raises(LlmConfigurationError):
        provider.generate_image(b"image", "prompt", response_model=VisionReceipt)


@pytest.mark.parametrize("timed_out", [False, True])
def test_image_has_distinct_model_and_no_http_retry(timed_out):
    requests = []
    model = VisionReceipt(
        store_name=None, purchase_datetime=None, total_amount=None, items=[]
    )

    def handle(request):
        requests.append(request.url.path)
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["vision", "completion"]})
        body = json.loads(request.content)
        assert body["model"] == "qwen3.5:9b-q4_K_M"
        assert body["messages"][0]["images"] == ["aW1hZ2U="]
        assert body["think"] is False
        if timed_out:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {"role": "assistant", "content": model.model_dump_json()},
            },
        )

    provider = OllamaLlmProvider(
        ReceiptVlmSettings(), transport=httpx.MockTransport(handle)
    )
    if timed_out:
        with pytest.raises(LlmTimeoutError):
            provider.generate_image(b"image", "prompt", response_model=VisionReceipt)
    else:
        assert (
            provider.generate_image(b"image", "prompt", response_model=VisionReceipt)
            == model
        )
    assert requests == ["/api/show", "/api/chat"]
