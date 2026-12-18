class OcrProviderError(Exception):
    """Описывает общий сбой провайдера распознавания текста."""


class OcrConfigurationError(OcrProviderError):
    """Описывает отсутствующую или некорректную настройку OCR."""


class OcrRecognitionError(OcrProviderError):
    """Описывает сбой распознавания текста на изображении."""
