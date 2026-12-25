from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Path,
    Query,
    Response,
    UploadFile,
)
from sqlalchemy.orm import Session

from backend.app.api.dependencies.auth import get_current_user
from backend.app.core.config import image_settings
from backend.app.db.session import SessionLocal, get_db
from backend.app.models.user import User
from backend.app.schemas.request import (
    ReceiptItemCreateRequest,
    ReceiptItemUpdateRequest,
    ReceiptListParams,
    ReceiptReprocessRequest,
    ReceiptUpdateRequest,
)
from backend.app.schemas.response import (
    ReceiptDetailResponse,
    ReceiptImageUrlResponse,
    ReceiptItemResponse,
    ReceiptListResponse,
    ReceiptReprocessResponse,
    ReceiptResponse,
)
from backend.app.services.receipt.receipt_processing_service import (
    ReceiptProcessingService,
)
from backend.app.services.receipt.receipt_service import ReceiptService
from backend.app.services.receipt.receipt_upload_service import ReceiptUploadService
from backend.app.storage.factory import get_object_storage
from backend.app.storage.interface import ObjectStorage
from backend.app.workers.queue import receipt_job_id

router = APIRouter()


@router.get("/api/receipts", response_model=ReceiptListResponse)
def get_receipts_with_pagination(
    params: Annotated[ReceiptListParams, Query()],
    user: Annotated[User, Depends(get_current_user)],
    db_session: Annotated[Session, Depends(get_db)],
) -> ReceiptListResponse:
    """Возвращает страницу чеков пользователя и общее число результатов."""
    receipts, total = ReceiptService(db_session).get_receipts(
        user_id=user.user_id, params=params
    )
    total_pages = (total + params.page_size - 1) // params.page_size

    return ReceiptListResponse(
        items=[ReceiptResponse.model_validate(receipt) for receipt in receipts],
        page=params.page,
        page_size=params.page_size,
        total=total,
        total_pages=total_pages,
    )


@router.get("/api/receipts/{receipt_id}", response_model=ReceiptDetailResponse)
def get_receipt_by_id(
    receipt_id: Annotated[UUID, Path()],
    db_session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ReceiptDetailResponse:
    """Возвращает подробные данные чека текущего пользователя."""
    receipt = ReceiptService(db_session).get_receipt_by_id(receipt_id, user.user_id)
    return ReceiptDetailResponse.model_validate(receipt)


@router.patch("/api/receipts/{receipt_id}", response_model=ReceiptResponse)
def update_receipt(
    receipt_id: Annotated[UUID, Path()],
    payload: ReceiptUpdateRequest,
    db_session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ReceiptResponse:
    """Обновляет реквизиты чека текущего пользователя."""
    receipt = ReceiptService(db_session).update_receipt(
        payload=payload, receipt_id=receipt_id, user_id=user.user_id
    )

    return ReceiptResponse.model_validate(receipt)


@router.post("/api/receipts/{receipt_id}/review", response_model=ReceiptResponse)
def review_receipt_manually(
    receipt_id: UUID,
    db_session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ReceiptResponse:
    """Переводит чек пользователя в режим ручной проверки."""
    receipt = ReceiptService(db_session).review_receipt_manually(
        receipt_id, user.user_id
    )
    return ReceiptResponse.model_validate(receipt)


@router.post("/api/receipts/{receipt_id}/confirm", response_model=ReceiptResponse)
def confirm_receipt(
    receipt_id: Annotated[UUID, Path()],
    db_session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ReceiptResponse:
    """Подтверждает чек текущего пользователя."""
    receipt = ReceiptService(db_session).confirm_receipt(receipt_id, user.user_id)
    return ReceiptResponse.model_validate(receipt)


@router.delete("/api/receipts/{receipt_id}", status_code=204)
def delete_receipt(
    receipt_id: Annotated[UUID, Path()],
    db_session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    object_storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> None:
    """Удаляет чек пользователя и инициирует очистку его изображений."""
    ReceiptService(db_session).delete_receipt(
        receipt_id=receipt_id,
        user_id=user.user_id,
        object_storage=object_storage,
        cleanup_session_factory=SessionLocal,
    )


@router.post(
    "/api/receipts/{receipt_id}/items",
    status_code=201,
    response_model=ReceiptItemResponse,
)
def create_receipt_item(
    payload: ReceiptItemCreateRequest,
    receipt_id: Annotated[UUID, Path()],
    db_session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ReceiptItemResponse:
    """Добавляет позицию в чек текущего пользователя."""
    receipt_item = ReceiptService(db_session).create_receipt_item(
        payload=payload, receipt_id=receipt_id, user_id=user.user_id
    )

    return ReceiptItemResponse.model_validate(receipt_item)


@router.patch(
    "/api/receipts/{receipt_id}/items/{receipt_item_id}",
    response_model=ReceiptItemResponse,
)
def update_receipt_item(
    receipt_id: Annotated[UUID, Path()],
    receipt_item_id: Annotated[UUID, Path()],
    payload: ReceiptItemUpdateRequest,
    db_session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ReceiptItemResponse:
    """Обновляет указанную позицию в чеке текущего пользователя."""
    receipt_item = ReceiptService(db_session).update_receipt_item(
        payload=payload,
        receipt_id=receipt_id,
        receipt_item_id=receipt_item_id,
        user_id=user.user_id,
    )

    return ReceiptItemResponse.model_validate(receipt_item)


@router.delete(
    "/api/receipts/{receipt_id}/items/{receipt_item_id}",
    status_code=204,
)
def delete_receipt_item(
    receipt_id: Annotated[UUID, Path()],
    receipt_item_id: Annotated[UUID, Path()],
    db_session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> None:
    """Удаляет указанную позицию из чека текущего пользователя."""
    ReceiptService(db_session).delete_receipt_item(
        receipt_id=receipt_id,
        receipt_item_id=receipt_item_id,
        user_id=user.user_id,
    )


@router.post("/api/receipts/upload", status_code=201, response_model=ReceiptResponse)
def upload_receipt(
    file: Annotated[UploadFile, File()],
    user: Annotated[User, Depends(get_current_user)],
    db_session: Annotated[Session, Depends(get_db)],
    object_storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> ReceiptResponse:
    """Загружает фотографию пользователя и создаёт чек для обработки."""
    service = ReceiptUploadService(
        db_session=db_session,
        object_storage=object_storage,
        cleanup_session_factory=SessionLocal,
    )
    receipt = service.upload(user_id=user.user_id, file=file.file)
    return ReceiptResponse.model_validate(receipt)


@router.post("/api/receipts/image-preview")
def preview_receipt_upload(
    file: Annotated[UploadFile, File()],
    _user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """Возвращает JPEG для предпросмотра выбранного файла."""
    return Response(
        ReceiptUploadService.preview(file.file),
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/receipts/{receipt_id}/image-preview")
def get_receipt_image_preview(
    receipt_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    db_session: Annotated[Session, Depends(get_db)],
    object_storage: Annotated[ObjectStorage, Depends(get_object_storage)],
) -> Response:
    """Возвращает совместимый предпросмотр сохранённого фото владельцу."""
    return Response(
        ReceiptService(db_session).get_image_preview(
            receipt_id, user.user_id, object_storage
        ),
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/api/receipts/{receipt_id}/image-url",
    status_code=200,
    response_model=ReceiptImageUrlResponse,
)
def get_receipt_image_url(
    response: Response,
    receipt_id: Annotated[UUID, Path()],
    user: Annotated[User, Depends(get_current_user)],
    db_session: Annotated[Session, Depends(get_db)],
    object_storage: Annotated[
        ObjectStorage,
        Depends(get_object_storage),
    ],
) -> ReceiptImageUrlResponse:
    """Возвращает временную подписанную ссылку на фотографию чека."""
    image_url, preview_url = ReceiptService(db_session).get_image_urls(
        receipt_id=receipt_id,
        user_id=user.user_id,
        object_storage=object_storage,
        expires_seconds=image_settings.url_ttl_seconds,
    )

    response.headers["Cache-Control"] = "no-store"

    return ReceiptImageUrlResponse(
        image_url=image_url,
        expires_in=image_settings.url_ttl_seconds,
        preview_url=preview_url,
    )


@router.post(
    "/api/receipts/{receipt_id}/reprocess",
    status_code=202,
    response_model=ReceiptReprocessResponse,
)
def reprocess_receipt(
    receipt_id: Annotated[UUID, Path()],
    user: Annotated[User, Depends(get_current_user)],
    payload: ReceiptReprocessRequest | None = None,
) -> ReceiptReprocessResponse:
    """Подготавливает повторное распознавание чека и возвращает данные задачи."""
    service = ReceiptProcessingService(SessionLocal)

    ticket = service.prepare_process(
        receipt_id=receipt_id,
        user_id=user.user_id,
        replace_items=payload.replace_items if payload else False,
    )

    return ReceiptReprocessResponse(
        receipt_id=ticket.receipt_id,
        processing_version=ticket.processing_version,
        job_id=receipt_job_id(ticket.receipt_id, ticket.processing_version),
    )
