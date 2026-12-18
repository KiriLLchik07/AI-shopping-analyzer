from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.app.core.exceptions import (
    AuthenticationError,
    BusinessRuleError,
    ConflictError,
    LlmReportInputError,
    LlmReportStorageUnavailableError,
    NotFoundError,
    ReceiptDeletionUnavailableError,
    ReceiptImageUnavailableError,
    ReceiptUploadUnavailableError,
    TooManyRequestsError,
    UploadTooLargeError,
)
from backend.app.llm.exceptions import (
    LlmProviderError,
    LlmResponseValidationError,
    LlmTimeoutError,
    NoConfirmedPurchasesError,
)


def not_found_handler(
    _request: Request,
    error: NotFoundError,
) -> JSONResponse:
    """Возвращает ответ 404, если запрошенный ресурс не найден."""
    return JSONResponse(
        status_code=404,
        content={"detail": error.detail},
    )


def authentication_handler(
    _request: Request,
    error: AuthenticationError,
) -> JSONResponse:
    """Возвращает ответ 401 при ошибке аутентификации."""
    return JSONResponse(
        status_code=401,
        content={"detail": error.detail},
    )


def conflict_handler(
    _request: Request,
    error: ConflictError,
) -> JSONResponse:
    """Возвращает ответ 409 при конфликте с текущим состоянием ресурса."""
    return JSONResponse(
        status_code=409,
        content={"detail": error.detail},
    )


def business_rule_handler(
    _request: Request,
    error: BusinessRuleError,
) -> JSONResponse:
    """Возвращает ответ 400 при нарушении бизнес-правила."""
    return JSONResponse(
        status_code=400,
        content={"detail": error.detail},
    )


def too_many_requests_handler(
    _request: Request,
    error: TooManyRequestsError,
) -> JSONResponse:
    """Возвращает ответ 429 с временем ожидания в заголовке Retry-After."""
    return JSONResponse(
        status_code=429,
        content={"detail": error.detail},
        headers={"Retry-After": str(error.retry_after)},
    )


def upload_too_large_handler(
    _request: Request,
    error: UploadTooLargeError,
) -> JSONResponse:
    """Возвращает ответ 413 при превышении лимита размера изображения."""
    return JSONResponse(
        status_code=413,
        content={"detail": error.detail},
    )


def receipt_upload_unavailable_handler(
    _request: Request,
    error: ReceiptUploadUnavailableError,
) -> JSONResponse:
    """Возвращает ответ 503 при временной недоступности загрузки чека."""
    return JSONResponse(
        status_code=503,
        content={"detail": error.detail},
    )


def receipt_image_unavailable_handler(
    _request: Request,
    error: ReceiptImageUnavailableError,
) -> JSONResponse:
    """Возвращает некэшируемый ответ 503 при сбое выдачи ссылки на фото."""
    return JSONResponse(
        status_code=503,
        content={"detail": error.detail},
        headers={"Cache-Control": "no-store"},
    )


def receipt_deletion_unavailable_handler(
    _request: Request, error: ReceiptDeletionUnavailableError
) -> JSONResponse:
    """Возвращает ответ 503 при временной недоступности удаления чека."""
    return JSONResponse(status_code=503, content={"detail": error.detail})


def llm_provider_handler(_request: Request, error: LlmProviderError) -> JSONResponse:
    """Выбирает статус HTTP по типу сбоя LLM и возвращает публичный код ошибки."""
    if isinstance(error, LlmTimeoutError):
        status = 504
    elif isinstance(error, LlmResponseValidationError):
        status = 502
    else:
        status = 503
    return JSONResponse(
        status_code=status,
        content={"detail": type(error).message, "code": error.code},
        headers={"Cache-Control": "no-store"},
    )


def llm_no_purchases_handler(
    _request: Request, _error: NoConfirmedPurchasesError
) -> JSONResponse:
    """Возвращает ответ 400 при отсутствии подтверждённых покупок за месяц."""
    return JSONResponse(
        status_code=400,
        content={
            "detail": "За выбранный месяц нет подтверждённых покупок.",
            "code": "llm_no_confirmed_purchases",
        },
        headers={"Cache-Control": "no-store"},
    )


def llm_input_handler(_request: Request, _error: LlmReportInputError) -> JSONResponse:
    """Возвращает ответ 422, если не удалось подготовить данные для отчёта."""
    return JSONResponse(
        status_code=422,
        content={
            "detail": LlmReportInputError.default_detail,
            "code": "llm_invalid_input",
        },
        headers={"Cache-Control": "no-store"},
    )


def llm_storage_handler(
    _request: Request, _error: LlmReportStorageUnavailableError
) -> JSONResponse:
    """Возвращает ответ 503 при сбое чтения или сохранения отчёта."""
    return JSONResponse(
        status_code=503,
        content={
            "detail": LlmReportStorageUnavailableError.default_detail,
            "code": "llm_storage_unavailable",
        },
        headers={"Cache-Control": "no-store"},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Регистрирует в FastAPI обработчики ошибок приложения."""
    app.add_exception_handler(LlmProviderError, llm_provider_handler)
    app.add_exception_handler(NoConfirmedPurchasesError, llm_no_purchases_handler)
    app.add_exception_handler(LlmReportInputError, llm_input_handler)
    app.add_exception_handler(LlmReportStorageUnavailableError, llm_storage_handler)
    app.add_exception_handler(
        ReceiptDeletionUnavailableError, receipt_deletion_unavailable_handler
    )
    app.add_exception_handler(NotFoundError, not_found_handler)
    app.add_exception_handler(AuthenticationError, authentication_handler)
    app.add_exception_handler(ConflictError, conflict_handler)
    app.add_exception_handler(BusinessRuleError, business_rule_handler)
    app.add_exception_handler(TooManyRequestsError, too_many_requests_handler)
    app.add_exception_handler(UploadTooLargeError, upload_too_large_handler)
    app.add_exception_handler(
        ReceiptUploadUnavailableError, receipt_upload_unavailable_handler
    )
    app.add_exception_handler(
        ReceiptImageUnavailableError,
        receipt_image_unavailable_handler,
    )
