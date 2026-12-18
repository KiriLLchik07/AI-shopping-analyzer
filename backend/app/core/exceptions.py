# Базовый класс Исключений приложения
class ApplicationError(Exception):
    """Описывает ошибку приложения с сообщением для ответа API."""

    default_detail = "Application error"

    def __init__(self, detail: str | None = None) -> None:
        """Сохраняет переданное сообщение ошибки или подставляет стандартное."""
        self.detail = detail or self.default_detail
        super().__init__(self.detail)


# Основные категории ошибок
# 404
class NotFoundError(ApplicationError):
    """Описывает отсутствие запрошенного ресурса."""

    default_detail = "Resource not found"


# 409
class ConflictError(ApplicationError):
    """Описывает конфликт операции с текущим состоянием ресурса."""

    default_detail = "Resource conflict"


# 401
class AuthenticationError(ApplicationError):
    """Описывает ошибку проверки личности или сессии пользователя."""

    default_detail = "Authentication required"


# 400
class BusinessRuleError(ApplicationError):
    """Описывает операцию, запрещённую бизнес-правилом."""

    default_detail = "Operation is not allowed"


# 429
class TooManyRequestsError(ApplicationError):
    """Описывает превышение лимита запросов со временем до следующей попытки."""

    default_detail = "Too many requests"

    def __init__(
        self,
        retry_after: int,
        detail: str | None = None,
    ) -> None:
        """Сохраняет время ожидания до следующего запроса и сообщение ошибки."""
        self.retry_after = retry_after
        super().__init__(detail)


# Далее идут кастомные ошибки, каждая из которых принадлежит конкретному блоку
class ReceiptNotFoundError(NotFoundError):
    """Описывает отсутствие запрошенного чека."""

    default_detail = "Receipt not found"


class InvalidCredentialsError(AuthenticationError):
    """Описывает вход с неверной почтой или паролем."""

    default_detail = "Invalid email or password"


class SessionRequiredError(AuthenticationError):
    """Описывает запрос без обязательной сессии."""

    default_detail = "Authentication required"


class InvalidSessionError(AuthenticationError):
    """Описывает запрос с недействительной сессией."""

    default_detail = "Session is invalid"


class TooManyLoginAttemptsError(TooManyRequestsError):
    """Описывает превышение лимита попыток входа."""

    default_detail = "Too many login attempts"


class EmailAlreadyExistsError(ConflictError):
    """Описывает конфликт регистрации с уже занятой электронной почтой."""

    default_detail = "User with this email already exists"


class InvalidCurrentPasswordError(BusinessRuleError):
    """Описывает смену пароля с неверным текущим паролем."""

    default_detail = "Current password is incorrect"


class PasswordReuseError(BusinessRuleError):
    """Описывает попытку установить пароль, совпадающий с текущим."""

    default_detail = "New password must differ from current password"


class ReceiptItemNotFoundError(NotFoundError):
    """Описывает отсутствие запрошенной позиции чека."""

    default_detail = "Receipt item not found"


class CategoryNotFoundError(NotFoundError):
    """Описывает отсутствие запрошенной категории."""

    default_detail = "Category not found"


class InvalidReceiptImageError(BusinessRuleError):
    """Описывает ошибку проверки изображения чека."""

    default_detail = "Invalid receipt image"


class UploadTooLargeError(ApplicationError):
    """Описывает превышение допустимого размера загружаемого изображения."""

    default_detail = "Image exceeds the configured size limit"


class ReceiptUploadUnavailableError(ApplicationError):
    """Описывает временную недоступность загрузки чека."""

    default_detail = "Receipt upload is temporarily unavailable"


class ReceiptImageUnavailableError(ApplicationError):
    """Описывает сбой при выдаче временной ссылки на изображение чека."""

    default_detail = "Could not generate receipt image URL"


class ReceiptDeletionUnavailableError(ApplicationError):
    """Описывает временную недоступность удаления чека."""

    default_detail = "Receipt deletion is temporarily unavailable"


class ReceiptProcessingConflictError(ConflictError):
    """Описывает конфликт распознавания с уже сохранёнными позициями чека."""

    default_detail = (
        "Receipt already contains items. "
        "Automatic processing cannot replace them without an explicit reprocess."
    )


class LlmReportInputError(ApplicationError):
    """Описывает ошибку подготовки исходных данных для отчёта."""

    default_detail = "Не удалось подготовить данные отчёта. Проверьте период и активные пользовательские правила."


class LlmReportStorageUnavailableError(ApplicationError):
    """Описывает сбой при чтении или сохранении отчёта."""

    default_detail = "Не удалось прочитать или сохранить отчёт. Попробуйте позже."


class LlmReportNotFoundError(NotFoundError):
    """Описывает отсутствие запрошенного отчёта."""

    default_detail = "Отчёт не найден."
