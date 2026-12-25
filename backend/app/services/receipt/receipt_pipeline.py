from abc import ABC, abstractmethod

from backend.app.core.config import (
    image_settings,
    parsing_settings,
    receipt_vlm_settings,
)
from backend.app.image_processing.factory import get_image_orientation_normalizer
from backend.app.image_processing.orientation import ImageOrientationNormalizer
from backend.app.ocr.exceptions import OcrConfigurationError
from backend.app.ocr.factory import get_ocr_provider
from backend.app.ocr.interface import OcrProvider
from backend.app.ocr.vision_receipt import (
    VISION_PREFIX,
    QwenReceiptProvider,
    adapt_vision_receipt,
)
from backend.app.parsing.confidence import ocr_line_confidences
from backend.app.parsing.receipt_parser import ReceiptParser
from backend.app.schemas.items import ReceiptItemData
from backend.app.schemas.ocr import OcrResult
from backend.app.schemas.parsing import ReceiptParsingResult
from backend.app.schemas.processing import (
    ReceiptPreprocessingResult,
    ReceiptProcessingInput,
    ReceiptProcessingResult,
)
from backend.app.storage.factory import get_object_storage
from backend.app.storage.interface import ObjectStorage


class ReceiptPipeline(ABC):
    """Описывает этапы подготовки изображения, распознавания и разбора чека."""

    def parse_with_metadata(self, result: OcrResult) -> ReceiptProcessingResult:
        """Разбирает исходный текст из результата OCR."""
        return self.parse(result.raw_text)

    def recognize_with_metadata(self, image: bytes) -> OcrResult:
        """Оборачивает распознанный текст в объект результата OCR."""
        return OcrResult(raw_text=self.recognize(image))

    def preprocess_with_metadata(
        self, source: ReceiptProcessingInput
    ) -> ReceiptPreprocessingResult:
        """Оборачивает подготовленное изображение в результат предобработки."""
        return ReceiptPreprocessingResult(image=self.preprocess(source))

    @abstractmethod
    def preprocess(self, source: ReceiptProcessingInput) -> bytes:
        """Подготавливает изображение чека к распознаванию."""

    @abstractmethod
    def recognize(self, image: bytes) -> str:
        """Распознаёт текст на подготовленном изображении."""

    @abstractmethod
    def parse(self, raw_text: str) -> ReceiptProcessingResult:
        """Разбирает распознанный текст чека на реквизиты и позиции."""


class UnconfiguredReceiptPipeline(ReceiptPipeline):
    """Обрабатывает изображение чека с переданными компонентами OCR и разбора."""

    def __init__(
        self,
        object_storage: ObjectStorage,
        orientation_normalizer: ImageOrientationNormalizer,
        ocr_provider: OcrProvider | None = None,
        parser: ReceiptParser | None = None,
    ) -> None:
        """Сохраняет компоненты обработки и создаёт парсер по умолчанию при необходимости."""
        self.object_storage = object_storage
        self.orientation_normalizer = orientation_normalizer
        self.ocr_provider = ocr_provider
        self.parser = parser if parser is not None else ReceiptParser()

    def preprocess(self, source: ReceiptProcessingInput) -> bytes:
        """Возвращает подготовленное изображение чека."""
        return self.preprocess_with_metadata(source).image

    def preprocess_with_metadata(
        self, source: ReceiptProcessingInput
    ) -> ReceiptPreprocessingResult:
        """Скачивает фото и корректирует ориентацию с сохранением отчёта."""
        original = self.object_storage.download(
            source.image_object_key, max_bytes=image_settings.max_upload_bytes
        )
        result = self.orientation_normalizer.normalize_with_report(original)
        return ReceiptPreprocessingResult(
            image=result.image, orientation_report=result.report
        )

    def recognize(self, image: bytes) -> str:
        """Возвращает текст, распознанный на подготовленном изображении."""
        return self.recognize_with_metadata(image).raw_text

    def recognize_with_metadata(self, image: bytes) -> OcrResult:
        """Запрашивает полный результат у настроенного провайдера OCR."""
        if self.ocr_provider is None:
            raise OcrConfigurationError("OCR provider is not configured")
        return self.ocr_provider.recognize(image)

    def parse(self, raw_text: str) -> ReceiptProcessingResult:
        """Разбирает текст чека и преобразует позиции в формат сохранения."""
        parsed = (
            adapt_vision_receipt(raw_text, self.parser)
            if raw_text.startswith(VISION_PREFIX)
            else self.parser.parse(raw_text)
        )
        return self._processing_result(parsed)

    def parse_with_metadata(self, result: OcrResult) -> ReceiptProcessingResult:
        """Разбирает текст с учётом уверенности OCR, если переданы фрагменты."""
        if not result.fragments:
            return self.parse(result.raw_text)
        parsed = self.parser.parse(
            result.raw_text, line_confidences=ocr_line_confidences(result)
        )
        return self._processing_result(parsed)

    @staticmethod
    def _processing_result(parsed: ReceiptParsingResult) -> ReceiptProcessingResult:
        """Преобразует результат разбора в данные для сохранения чека."""
        return ReceiptProcessingResult(
            raw_ocr_text=parsed.raw_ocr_text,
            items=tuple(
                ReceiptItemData.model_validate(item.model_dump(exclude_none=True))
                for item in parsed.items
            ),
            parsed_receipt=parsed,
        )


def get_receipt_pipeline() -> ReceiptPipeline:
    """Создаёт обработчик чеков с настроенным хранилищем, OCR и парсером."""
    return UnconfiguredReceiptPipeline(
        object_storage=get_object_storage(),
        orientation_normalizer=get_image_orientation_normalizer(),
        ocr_provider=QwenReceiptProvider(receipt_vlm_settings)
        if receipt_vlm_settings.enabled
        else get_ocr_provider(),
        parser=ReceiptParser(
            timezone=parsing_settings.timezone,
            total_tolerance=parsing_settings.total_tolerance,
        ),
    )
