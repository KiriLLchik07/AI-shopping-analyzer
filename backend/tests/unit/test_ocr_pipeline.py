from unittest.mock import Mock

import pytest

from backend.app.core.config import ReceiptVlmSettings
from backend.app.core.receipt_processing_errors import get_safe_processing_error
from backend.app.ocr.exceptions import OcrConfigurationError, OcrRecognitionError
from backend.app.ocr.vision_receipt import QwenReceiptProvider
from backend.app.schemas.ocr import OcrResult
from backend.app.services.receipt.receipt_pipeline import (
    UnconfiguredReceiptPipeline,
    get_receipt_pipeline,
)


def test_pipeline_delegates_to_provider_and_keeps_metadata():
    provider = Mock()
    provider.recognize.return_value = OcrResult(
        raw_text="МОЛОКО\n100.00", confidence=0.9
    )
    pipeline = UnconfiguredReceiptPipeline(Mock(), Mock(), provider)
    assert pipeline.recognize(b"image") == "МОЛОКО\n100.00"
    assert pipeline.recognize_with_metadata(b"image").confidence == 0.9
    provider.recognize.assert_called_with(b"image")


def test_production_factory_uses_qwen_by_default(monkeypatch):
    from backend.app.services.receipt import receipt_pipeline

    monkeypatch.delenv("RECEIPT_VLM_ENABLED", raising=False)
    monkeypatch.delenv("RECEIPT_VLM_MODEL_NAME", raising=False)
    monkeypatch.setattr(
        receipt_pipeline, "receipt_vlm_settings", ReceiptVlmSettings(_env_file=None)
    )
    monkeypatch.setattr(receipt_pipeline, "get_object_storage", Mock)
    monkeypatch.setattr(receipt_pipeline, "get_image_orientation_normalizer", Mock)
    provider = get_receipt_pipeline().ocr_provider
    assert isinstance(provider, QwenReceiptProvider)
    assert provider.config.model_name == "qwen3.5:9b-q4_K_M"


def test_production_factory_connects_paddle_when_qwen_is_disabled(monkeypatch):
    from backend.app.services.receipt import receipt_pipeline

    provider = Mock()
    monkeypatch.setattr(
        receipt_pipeline, "receipt_vlm_settings", ReceiptVlmSettings(enabled=False)
    )
    monkeypatch.setattr(receipt_pipeline, "get_ocr_provider", lambda: provider)
    monkeypatch.setattr(receipt_pipeline, "get_object_storage", Mock)
    monkeypatch.setattr(receipt_pipeline, "get_image_orientation_normalizer", Mock)
    assert get_receipt_pipeline().ocr_provider is provider


@pytest.mark.parametrize("error_type", [OcrConfigurationError, OcrRecognitionError])
def test_pipeline_propagates_typed_error_and_safe_message(error_type):
    provider = Mock()
    provider.recognize.side_effect = error_type("PRIVATE SDK traceback")
    with pytest.raises(error_type) as caught:
        UnconfiguredReceiptPipeline(Mock(), Mock(), provider).recognize(b"image")
    assert "PRIVATE" not in get_safe_processing_error(caught.value).message
