class LlmProviderError(Exception):
    """Описывает ошибку провайдера LLM с публичным кодом и сообщением."""

    code = "llm_provider_error"
    message = "Не удалось сформировать отчёт. Попробуйте позже."

    def __init__(self, message: str | None = None) -> None:
        """Передаёт исключению заданное или стандартное сообщение."""
        super().__init__(message or self.message)


class LlmConfigurationError(LlmProviderError):
    """Описывает ошибку настройки провайдера или модели."""

    code = "llm_configuration_error"
    message = "Не удалось запустить настроенную модель. Проверьте настройки Ollama."


class LlmUnavailableError(LlmProviderError):
    """Описывает временную недоступность сервиса генерации отчётов."""

    code = "llm_unavailable"
    message = "Сервис формирования отчётов временно недоступен. Попробуйте позже."


class LlmTimeoutError(LlmProviderError):
    """Описывает превышение времени ожидания ответа от модели."""

    code = "llm_timeout"
    message = "Модель не успела сформировать отчёт. Попробуйте позже."


class LlmResponseValidationError(LlmProviderError):
    """Описывает несоответствие ответа модели требованиям к отчёту."""

    code = "llm_invalid_response"
    message = "Модель вернула отчёт неверного формата. Попробуйте ещё раз."


class NoConfirmedPurchasesError(Exception):
    """Описывает отсутствие подтверждённых покупок за месяц отчёта."""
