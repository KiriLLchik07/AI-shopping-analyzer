from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier, Event
from unittest.mock import Mock, call
from uuid import UUID, uuid4

import pytest
from rq.timeouts import JobTimeoutException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, OperationalError

from backend.app.api.dependencies.auth import get_current_user
from backend.app.core.exceptions import ReceiptProcessingConflictError
from backend.app.core.receipt_processing_errors import get_safe_processing_error
from backend.app.db.session import SessionLocal
from backend.app.main import app
from backend.app.models import Receipt, ReceiptItem, User
from backend.app.models.enums import ProcessingStatus, ReceiptReviewStatus
from backend.app.ocr.exceptions import OcrConfigurationError, OcrRecognitionError
from backend.app.repositories.receipt_processing_repository import (
    ReceiptProcessingRepository,
)
from backend.app.schemas.ocr import OcrFragment, OcrResult
from backend.app.schemas.orientation import OrientationDecision, OrientationReport
from backend.app.schemas.processing import (
    ReceiptPreprocessingResult,
    ReceiptProcessingInput,
    ReceiptProcessingResult,
)
from backend.app.schemas.request import ReceiptItemCreateRequest
from backend.app.services.receipt.receipt_pipeline import (
    ReceiptPipeline,
    UnconfiguredReceiptPipeline,
)
from backend.app.services.receipt.receipt_processing_service import (
    ReceiptProcessingService,
    SaveProcessingOutcome,
)
from backend.app.storage.exception import ObjectStorageError
from backend.app.workers import jobs, receipt_dispatcher

pytestmark = pytest.mark.integration


@pytest.fixture
def receipt_id() -> UUID:
    with SessionLocal.begin() as session:
        user = User(
            user_name="Processing",
            user_surname="Test",
            user_mail=f"{uuid4()}@example.com",
            user_password_hash="test-password-hash",
        )
        receipt = Receipt(
            user=user,
            image_object_key="receipts/processing-test.jpg",
            processing_status=ProcessingStatus.QUEUED,
        )
        session.add(receipt)
        session.flush()
        return receipt.receipt_id


def set_processing_status(receipt_id, status):
    with SessionLocal.begin() as session:
        session.get(Receipt, receipt_id).processing_status = status


def make_result() -> ReceiptProcessingResult:
    return ReceiptProcessingResult(
        raw_ocr_text="Milk\nBread",
        items=(
            ReceiptItemCreateRequest(raw_name="Milk", quantity=1),
            ReceiptItemCreateRequest(raw_name="Bread", quantity=2),
        ),
    )


def configured_ocr_pipeline(provider):
    storage, normalizer = Mock(), Mock()
    storage.download.return_value = b"stored-image"
    normalizer.normalize_with_report.return_value = Mock(
        image=b"normalized-image",
        report=uncertain_orientation_report(),
    )
    return UnconfiguredReceiptPipeline(storage, normalizer, provider)


def test_worker_uses_injected_ocr_provider(receipt_id, monkeypatch):
    provider = Mock()
    provider.recognize.return_value = OcrResult(
        raw_text="МОЛОКО\nИТОГ 100.00", confidence=0.9
    )
    pipeline = configured_ocr_pipeline(provider)
    # Only the parser is substituted: production parsing is a later stage.
    parser = Mock(return_value=make_result())
    monkeypatch.setattr(pipeline, "parse", parser)
    monkeypatch.setattr(jobs, "get_receipt_pipeline", lambda: pipeline)
    jobs.process_receipt(str(receipt_id))
    provider.recognize.assert_called_once_with(b"normalized-image")
    parser.assert_called_once_with("МОЛОКО\nИТОГ 100.00")
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.raw_ocr_text == "МОЛОКО\nИТОГ 100.00"
        assert receipt.ocr_confidence == pytest.approx(0.9)
        assert receipt.processing_result_saved_at is not None


@pytest.mark.parametrize("confidence", [None, 0.0, 0.91, 1.0])
def test_ocr_is_committed_before_parser_and_retained_after_failure(
    receipt_id,
    monkeypatch,
    client,
    confidence,
):
    text = "МОЛОКО\nИТОГ 100.00"
    provider = Mock()
    provider.recognize.return_value = OcrResult(raw_text=text, confidence=confidence)
    pipeline = configured_ocr_pipeline(provider)

    def parse(raw_text):
        assert raw_text == text
        with SessionLocal() as session:
            receipt = session.get(Receipt, receipt_id)
            assert receipt.processing_status == ProcessingStatus.PARSING
            assert receipt.raw_ocr_text == text
            assert receipt.ocr_confidence == confidence
        raise NotImplementedError("Parser is not implemented")

    monkeypatch.setattr(pipeline, "parse", parse)
    monkeypatch.setattr(jobs, "get_receipt_pipeline", lambda: pipeline)
    with pytest.raises(NotImplementedError):
        jobs.process_receipt(str(receipt_id))
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.FAILED
        assert receipt.processing_result_saved_at is None
        assert receipt.items == []
        user = receipt.user
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    for url in (f"/api/receipts/{receipt_id}", "/api/receipts"):
        response = client.get(url)
        assert response.status_code == 200
        body = response.json()
        body = body["items"][0] if url == "/api/receipts" else body
        assert body["raw_ocr_text"] == text
        assert body["ocr_confidence"] == confidence
        assert body["processing_status"] == "failed"


def start_ocr(receipt_id):
    service = ReceiptProcessingService(SessionLocal)
    assert service.start_processing(receipt_id) is not None
    assert service.advance_status(
        receipt_id,
        ProcessingStatus.PREPROCESSING,
        ProcessingStatus.OCR_PROCESSING,
    )
    return service


def test_empty_ocr_text_is_saved_and_not_replaced_by_parser(receipt_id):
    service = start_ocr(receipt_id)
    assert service.save_ocr_result(receipt_id, OcrResult(raw_text="", confidence=None))
    service.save_result(receipt_id, make_result())
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.raw_ocr_text == ""
        assert receipt.ocr_confidence is None


def test_manual_retry_clears_ocr_and_rejects_old_results(receipt_id):
    service = start_ocr(receipt_id)
    old = OcrResult(raw_text="old text", confidence=0.4)
    assert service.save_ocr_result(receipt_id, old)
    assert service.mark_failed(receipt_id)
    with SessionLocal() as session:
        owner = session.get(Receipt, receipt_id).receipt_user_id
    version = service.prepare_process(receipt_id, owner, False).processing_version
    source = service.start_processing(receipt_id, version)
    assert source is not None and source.ocr_result is None
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.raw_ocr_text is None and receipt.ocr_confidence is None
        assert receipt.ocr_fragments is None
    assert not service.save_ocr_result(receipt_id, old, version)
    assert service.advance_status(
        receipt_id,
        ProcessingStatus.PREPROCESSING,
        ProcessingStatus.OCR_PROCESSING,
        version,
    )
    assert not service.save_ocr_result(receipt_id, old, 1)
    fresh = OcrResult(raw_text="new text", confidence=0.95)
    assert service.save_ocr_result(receipt_id, fresh, version)
    assert not service.save_ocr_result(receipt_id, old, version)
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.raw_ocr_text == fresh.raw_text
        assert receipt.ocr_confidence == fresh.confidence


@pytest.mark.parametrize(
    "ocr_result",
    [
        OcrResult(raw_text="", fragments=()),
        OcrResult(
            raw_text="Молоко\nХлеб",
            confidence=0.8,
            fragments=(
                OcrFragment(text="Молоко", confidence=0.7),
                OcrFragment(text="Хлеб", confidence=0.9),
            ),
        ),
    ],
)
def test_automatic_retry_resumes_from_saved_ocr(receipt_id, monkeypatch, ocr_result):
    provider = Mock()
    provider.recognize.return_value = ocr_result
    pipeline = configured_ocr_pipeline(provider)
    parse = Mock(side_effect=[JobTimeoutException("Job timed out"), make_result()])
    monkeypatch.setattr(pipeline, "parse_with_metadata", parse)
    monkeypatch.setattr(jobs, "get_receipt_pipeline", lambda: pipeline)

    with pytest.raises(JobTimeoutException):
        jobs.process_receipt(str(receipt_id), 1)
    with SessionLocal.begin() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.RETRY_SCHEDULED
        assert receipt.processing_error_code == "processing_timeout"
        assert receipt.items == []
        receipt.ocr_due_at = datetime.now(UTC)

    assert receipt_dispatcher.advance_due_receipt()
    assert (
        ReceiptProcessingService(SessionLocal).save_result(receipt_id, make_result(), 1)
        == SaveProcessingOutcome.STALE_JOB
    )
    jobs.process_receipt(str(receipt_id), 2)

    provider.recognize.assert_called_once_with(b"normalized-image")
    pipeline.object_storage.download.assert_called_once()
    assert parse.call_args_list == [call(ocr_result), call(ocr_result)]
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.SUCCEEDED
        assert receipt.receipt_status == ReceiptReviewStatus.NEEDS_REVIEW
        assert receipt.processing_version == 2
        assert receipt.automatic_ocr_retries == 1
        assert receipt.raw_ocr_text == ocr_result.raw_text
        assert receipt.ocr_confidence == ocr_result.confidence
        assert receipt.orientation_report is not None
        assert len(receipt.items) == 2


def test_legacy_raw_text_without_fragments_starts_with_preprocessing(receipt_id):
    with SessionLocal.begin() as session:
        receipt = session.get(Receipt, receipt_id)
        receipt.raw_ocr_text = "Text from an older worker"

    source = ReceiptProcessingService(SessionLocal).start_processing(receipt_id)

    assert source is not None and source.ocr_result is None
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.PREPROCESSING
        assert receipt.raw_ocr_text is None


def test_retry_after_database_disconnect_during_save_keeps_ocr(receipt_id, monkeypatch):
    provider = Mock()
    provider.recognize.return_value = OcrResult(raw_text="Молоко")
    pipeline = configured_ocr_pipeline(provider)
    monkeypatch.setattr(pipeline, "parse", Mock(return_value=make_result()))
    monkeypatch.setattr(jobs, "get_receipt_pipeline", lambda: pipeline)
    store_result = ReceiptProcessingRepository.store_result

    def disconnect_before_commit(
        repository: ReceiptProcessingRepository, **kwargs
    ) -> None:
        store_result(repository, **kwargs)
        pid = repository.session.scalar(select(func.pg_backend_pid()))
        with SessionLocal() as control:
            assert control.scalar(select(func.pg_terminate_backend(pid, 5000)))

    with monkeypatch.context() as patch:
        patch.setattr(
            ReceiptProcessingRepository, "store_result", disconnect_before_commit
        )
        with pytest.raises(OperationalError):
            jobs.process_receipt(str(receipt_id), 1)

    with SessionLocal.begin() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.RETRY_SCHEDULED
        assert receipt.processing_result_saved_at is None
        assert receipt.items == []
        receipt.ocr_due_at = datetime.now(UTC)

    assert receipt_dispatcher.advance_due_receipt()
    jobs.process_receipt(str(receipt_id), 2)

    provider.recognize.assert_called_once_with(b"normalized-image")
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.SUCCEEDED
        assert len(receipt.items) == 2


@pytest.mark.parametrize(
    "status", [s for s in ProcessingStatus if s != ProcessingStatus.OCR_PROCESSING]
)
def test_ocr_result_rejected_in_wrong_status(receipt_id, status):
    with SessionLocal.begin() as session:
        session.get(Receipt, receipt_id).processing_status = status
    assert not ReceiptProcessingService(SessionLocal).save_ocr_result(
        receipt_id,
        OcrResult(raw_text="late result", confidence=0.5),
    )
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == status
        assert receipt.raw_ocr_text is None and receipt.ocr_confidence is None


def test_ocr_save_rejects_missing_and_finished_receipt(receipt_id):
    service = ReceiptProcessingService(SessionLocal)
    result = OcrResult(raw_text="late result", confidence=0.5)
    assert not service.save_ocr_result(uuid4(), result)
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    service.save_result(receipt_id, make_result())
    with SessionLocal.begin() as session:
        session.get(
            Receipt, receipt_id
        ).processing_status = ProcessingStatus.OCR_PROCESSING
    assert not service.save_ocr_result(receipt_id, result)


def test_concurrent_ocr_saves_keep_one_consistent_result(receipt_id):
    start_ocr(receipt_id)
    barrier = Barrier(2)
    results = [
        OcrResult(raw_text="first", confidence=0.2),
        OcrResult(raw_text="second", confidence=0.8),
    ]

    def save(result):
        barrier.wait(timeout=5)
        return ReceiptProcessingService(SessionLocal).save_ocr_result(
            receipt_id, result
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(save, results))
    assert sorted(outcomes) == [False, True]
    winner = results[outcomes.index(True)]
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.PARSING
        assert receipt.raw_ocr_text == winner.raw_text
        assert receipt.ocr_confidence == winner.confidence


def test_ocr_and_status_rollback_together(receipt_id, monkeypatch):
    service = start_ocr(receipt_id)
    store = ReceiptProcessingRepository.store_ocr_result

    def fail_after_flush(repository, receipt, result):
        store(repository, receipt, result)
        raise RuntimeError("Transaction failed")

    monkeypatch.setattr(
        ReceiptProcessingRepository, "store_ocr_result", fail_after_flush
    )
    with pytest.raises(RuntimeError, match="Transaction failed"):
        service.save_ocr_result(receipt_id, OcrResult(raw_text="text", confidence=0.9))
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.OCR_PROCESSING
        assert receipt.raw_ocr_text is None and receipt.ocr_confidence is None


def test_provider_failure_marks_receipt_failed_before_parsing(receipt_id, monkeypatch):
    provider = Mock()
    provider.recognize.side_effect = OcrRecognitionError("PRIVATE SDK details")
    pipeline = configured_ocr_pipeline(provider)
    parser = Mock()
    monkeypatch.setattr(pipeline, "parse", parser)
    monkeypatch.setattr(jobs, "get_receipt_pipeline", lambda: pipeline)
    with pytest.raises(OcrRecognitionError):
        jobs.process_receipt(str(receipt_id))
    parser.assert_not_called()
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.FAILED
        assert receipt.processing_error_code == "ocr_failed"
        assert receipt.raw_ocr_text is None
        assert receipt.ocr_confidence is None
        assert "PRIVATE" not in receipt.processing_error_message
        assert not item_ids(receipt_id)


def item_ids(receipt_id: UUID) -> set[UUID]:
    with SessionLocal() as session:
        return set(
            session.scalars(
                select(ReceiptItem.receipt_item_id).where(
                    ReceiptItem.receipt_id == receipt_id
                )
            ).all()
        )


class StubPipeline(ReceiptPipeline):
    def preprocess(self, source: ReceiptProcessingInput) -> bytes:
        return b"test-image"

    def recognize(self, image: bytes) -> str:
        return "Milk\nBread"

    def parse(self, raw_text: str) -> ReceiptProcessingResult:
        return make_result()


def uncertain_orientation_report():
    return OrientationReport(
        exif_corrected=False,
        decision=OrientationDecision(
            accepted=False,
            correction_angle=None,
            reason="confident_disagreement",
            votes=(),
        ),
        model_rotation_enabled=True,
        applied_angle=0,
        needs_review=True,
        review_reason="confident_disagreement",
    )


def test_orientation_report_is_saved_before_ocr_failure_and_visible_in_api(
    receipt_id, monkeypatch, client
):
    report = uncertain_orientation_report()

    class Pipeline(StubPipeline):
        def preprocess_with_metadata(self, source):
            return ReceiptPreprocessingResult(image=b"image", orientation_report=report)

        def recognize(self, image):
            with SessionLocal() as session:
                receipt = session.get(Receipt, receipt_id)
                assert receipt.processing_status == ProcessingStatus.OCR_PROCESSING
                assert receipt.orientation_report == report.model_dump(mode="json")
            raise ValueError("OCR unavailable")

    monkeypatch.setattr(jobs, "get_receipt_pipeline", Pipeline)
    with pytest.raises(ValueError, match="OCR unavailable"):
        jobs.process_receipt(str(receipt_id))
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.FAILED
        owner = session.get(User, receipt.receipt_user_id)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: owner)
    response = client.get(f"/api/receipts/{receipt_id}")
    assert response.status_code == 200
    assert response.json()["orientation_report"] == report.model_dump(mode="json")


def test_uncertain_orientation_continues_processing_and_duplicate_job_keeps_report(
    receipt_id, monkeypatch
):
    report = uncertain_orientation_report()
    calls = []

    class Pipeline(StubPipeline):
        def preprocess_with_metadata(self, source):
            calls.append(True)
            return ReceiptPreprocessingResult(image=b"image", orientation_report=report)

    monkeypatch.setattr(jobs, "get_receipt_pipeline", Pipeline)
    jobs.process_receipt(str(receipt_id))
    jobs.process_receipt(str(receipt_id))
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.receipt_status == ReceiptReviewStatus.NEEDS_REVIEW
        assert receipt.orientation_report == report.model_dump(mode="json")
    assert calls == [True]


def test_reprocess_clears_orientation_and_stale_job_cannot_restore_it(receipt_id):
    service = ReceiptProcessingService(SessionLocal)
    report = uncertain_orientation_report()
    service.start_processing(receipt_id)
    assert service.advance_status(
        receipt_id,
        ProcessingStatus.PREPROCESSING,
        ProcessingStatus.OCR_PROCESSING,
        orientation_report=report,
    )
    service.mark_failed(receipt_id)
    with SessionLocal() as session:
        owner_id = session.get(Receipt, receipt_id).receipt_user_id
    ticket = service.prepare_process(receipt_id, owner_id, replace_items=False)
    set_processing_status(receipt_id, ProcessingStatus.QUEUED)
    assert service.start_processing(receipt_id, ticket.processing_version)
    assert not service.advance_status(
        receipt_id,
        ProcessingStatus.PREPROCESSING,
        ProcessingStatus.OCR_PROCESSING,
        processing_version=1,
        orientation_report=report,
    )
    with SessionLocal() as session:
        assert session.get(Receipt, receipt_id).orientation_report is None
    assert service.advance_status(
        receipt_id,
        ProcessingStatus.PREPROCESSING,
        ProcessingStatus.OCR_PROCESSING,
        processing_version=ticket.processing_version,
        orientation_report=report,
    )


def test_retry_clears_previous_attempt_orientation_report(receipt_id):
    service = ReceiptProcessingService(SessionLocal)
    service.start_processing(receipt_id)
    service.advance_status(
        receipt_id,
        ProcessingStatus.PREPROCESSING,
        ProcessingStatus.OCR_PROCESSING,
        orientation_report=uncertain_orientation_report(),
    )
    service.mark_failed(receipt_id)
    set_processing_status(receipt_id, ProcessingStatus.QUEUED)
    assert service.start_processing(receipt_id) is not None
    with SessionLocal() as session:
        assert session.get(Receipt, receipt_id).orientation_report is None


def processing_status(receipt_id: UUID) -> ProcessingStatus:
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt is not None
        return receipt.processing_status


def test_repeated_job_keeps_same_items(receipt_id, monkeypatch):
    calls = []

    class CountingPipeline(StubPipeline):
        def preprocess(self, source):
            calls.append(source.receipt_id)
            return super().preprocess(source)

    monkeypatch.setattr(jobs, "get_receipt_pipeline", CountingPipeline)
    jobs.process_receipt(str(receipt_id))
    first_ids = item_ids(receipt_id)
    jobs.process_receipt(str(receipt_id))
    assert len(first_ids) == 2
    assert item_ids(receipt_id) == first_ids
    assert calls == [receipt_id]
    assert processing_status(receipt_id) == ProcessingStatus.SUCCEEDED


def test_parallel_jobs_save_only_once(receipt_id, monkeypatch):
    entered = Event()
    release = Event()
    calls = []

    class PausingPipeline(StubPipeline):
        def preprocess(self, source):
            calls.append(source.receipt_id)
            entered.set()
            if not release.wait(timeout=10):
                raise TimeoutError("Test did not release pipeline")
            return super().preprocess(source)

    monkeypatch.setattr(jobs, "get_receipt_pipeline", PausingPipeline)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(jobs.process_receipt, str(receipt_id))
        try:
            assert entered.wait(timeout=5)
            second = executor.submit(jobs.process_receipt, str(receipt_id))
            second.result(timeout=5)
            assert calls == [receipt_id]
            assert processing_status(receipt_id) == ProcessingStatus.PREPROCESSING
        finally:
            release.set()
        first.result(timeout=10)
    assert len(item_ids(receipt_id)) == 2
    assert processing_status(receipt_id) == ProcessingStatus.SUCCEEDED


def test_failed_save_rolls_back_items_and_marker(
    receipt_id: UUID,
) -> None:
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    service = ReceiptProcessingService(SessionLocal)

    invalid_result = ReceiptProcessingResult(
        items=(
            ReceiptItemCreateRequest(raw_name="Valid", quantity=1),
            ReceiptItemCreateRequest(
                raw_name="Invalid category",
                quantity=1,
                category_id=uuid4(),  # Такой категории нет в БД.
            ),
        ),
    )

    with pytest.raises(IntegrityError):
        service.save_result(receipt_id, invalid_result)

    assert item_ids(receipt_id) == set()

    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt is not None
        assert receipt.processing_result_saved_at is None

    assert service.save_result(receipt_id, make_result()) == SaveProcessingOutcome.SAVED
    assert len(item_ids(receipt_id)) == 2


def test_retry_preserves_manual_edit(
    receipt_id: UUID,
) -> None:
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    service = ReceiptProcessingService(SessionLocal)
    service.save_result(receipt_id, make_result())

    with SessionLocal.begin() as session:
        item = session.scalar(
            select(ReceiptItem).where(
                ReceiptItem.receipt_id == receipt_id,
                ReceiptItem.raw_name == "Milk",
            )
        )
        assert item is not None
        edited_item_id = item.receipt_item_id
        item.raw_name = "Manually corrected milk"

    outcome = service.save_result(receipt_id, make_result())

    assert outcome == SaveProcessingOutcome.ALREADY_SAVED

    with SessionLocal() as session:
        item = session.get(ReceiptItem, edited_item_id)
        assert item is not None
        assert item.raw_name == "Manually corrected milk"


def test_retry_does_not_restore_manually_deleted_items(
    receipt_id: UUID,
) -> None:
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    service = ReceiptProcessingService(SessionLocal)
    service.save_result(receipt_id, make_result())

    with SessionLocal.begin() as session:
        session.execute(delete(ReceiptItem).where(ReceiptItem.receipt_id == receipt_id))

    outcome = service.save_result(receipt_id, make_result())

    assert outcome == SaveProcessingOutcome.ALREADY_SAVED
    assert item_ids(receipt_id) == set()


def test_existing_manual_items_are_preserved(
    receipt_id: UUID,
) -> None:
    with SessionLocal.begin() as session:
        session.add(
            ReceiptItem(
                receipt_id=receipt_id,
                raw_name="Manual item",
                quantity=1,
            )
        )

    original_ids = item_ids(receipt_id)
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    service = ReceiptProcessingService(SessionLocal)

    with pytest.raises(ReceiptProcessingConflictError):
        service.save_result(receipt_id, make_result())

    assert item_ids(receipt_id) == original_ids

    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt is not None
        assert receipt.processing_result_saved_at is None


def test_empty_result_is_also_saved_once(
    receipt_id: UUID,
) -> None:
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    service = ReceiptProcessingService(SessionLocal)
    empty_result = ReceiptProcessingResult(items=())

    assert service.save_result(receipt_id, empty_result) == SaveProcessingOutcome.SAVED
    assert (
        service.save_result(receipt_id, empty_result)
        == SaveProcessingOutcome.ALREADY_SAVED
    )


def test_deleted_receipt_is_skipped() -> None:
    service = ReceiptProcessingService(SessionLocal)

    assert (
        service.save_result(uuid4(), make_result())
        == SaveProcessingOutcome.RECEIPT_DELETED
    )


def test_status_is_committed_before_each_step(receipt_id, monkeypatch):
    observed = []

    class ObservingPipeline(StubPipeline):
        def preprocess(self, source):
            assert isinstance(source.receipt_id, UUID)
            observed.append(processing_status(receipt_id))
            return super().preprocess(source)

        def recognize(self, image):
            assert image == b"test-image"
            observed.append(processing_status(receipt_id))
            return super().recognize(image)

        def parse(self, raw_text):
            assert raw_text == "Milk\nBread"
            observed.append(processing_status(receipt_id))
            return ReceiptProcessingResult(items=make_result().items)

    monkeypatch.setattr(jobs, "get_receipt_pipeline", ObservingPipeline)
    jobs.process_receipt(str(receipt_id))
    assert observed == [
        ProcessingStatus.PREPROCESSING,
        ProcessingStatus.OCR_PROCESSING,
        ProcessingStatus.PARSING,
    ]
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.receipt_status == ReceiptReviewStatus.NEEDS_REVIEW
        assert receipt.raw_ocr_text == "Milk\nBread"
        assert receipt.processing_result_saved_at is not None
        assert len(receipt.items) == 2


@pytest.mark.parametrize(
    ("step", "expected_status"),
    [
        ("preprocess", ProcessingStatus.PREPROCESSING),
        ("recognize", ProcessingStatus.OCR_PROCESSING),
        ("parse", ProcessingStatus.PARSING),
    ],
)
def test_pipeline_error_sets_failed(receipt_id, monkeypatch, step, expected_status):
    pipeline = StubPipeline()

    def fail(*args):
        assert processing_status(receipt_id) == expected_status
        raise RuntimeError("Test pipeline failure")

    monkeypatch.setattr(pipeline, step, fail)
    monkeypatch.setattr(jobs, "get_receipt_pipeline", lambda: pipeline)
    with pytest.raises(RuntimeError, match="Test pipeline failure"):
        jobs.process_receipt(str(receipt_id))
    assert processing_status(receipt_id) == ProcessingStatus.FAILED
    assert item_ids(receipt_id) == set()
    with SessionLocal() as session:
        assert session.get(Receipt, receipt_id).processing_result_saved_at is None


def test_failed_receipt_can_be_started_again(receipt_id, monkeypatch):
    class FailingPipeline(StubPipeline):
        def recognize(self, image):
            raise RuntimeError("Temporary OCR failure")

    monkeypatch.setattr(jobs, "get_receipt_pipeline", FailingPipeline)
    with pytest.raises(RuntimeError, match="Temporary OCR failure"):
        jobs.process_receipt(str(receipt_id))
    assert processing_status(receipt_id) == ProcessingStatus.FAILED
    monkeypatch.setattr(jobs, "get_receipt_pipeline", StubPipeline)
    set_processing_status(receipt_id, ProcessingStatus.QUEUED)
    jobs.process_receipt(str(receipt_id))
    assert processing_status(receipt_id) == ProcessingStatus.SUCCEEDED
    assert len(item_ids(receipt_id)) == 2


@pytest.mark.parametrize(
    "status", [ProcessingStatus.SUCCEEDED, ProcessingStatus.FAILED]
)
def test_finished_receipt_status_cannot_be_overwritten(receipt_id, status):
    service = ReceiptProcessingService(SessionLocal)
    service.save_result(receipt_id, make_result())
    with SessionLocal.begin() as session:
        session.get(Receipt, receipt_id).processing_status = status
    assert service.start_processing(receipt_id) is None
    assert not service.advance_status(
        receipt_id, ProcessingStatus.PREPROCESSING, ProcessingStatus.OCR_PROCESSING
    )
    assert not service.mark_failed(receipt_id)
    assert processing_status(receipt_id) == status


def test_invalid_and_stale_transitions_do_not_change_status(receipt_id):
    service = ReceiptProcessingService(SessionLocal)
    assert service.start_processing(receipt_id) is not None
    with pytest.raises(ValueError, match="Unsupported processing transition"):
        service.advance_status(
            receipt_id, ProcessingStatus.PREPROCESSING, ProcessingStatus.PARSING
        )
    assert not service.advance_status(
        receipt_id, ProcessingStatus.OCR_PROCESSING, ProcessingStatus.PARSING
    )
    assert processing_status(receipt_id) == ProcessingStatus.PREPROCESSING


def test_deleted_during_preprocessing_stops_pipeline(receipt_id, monkeypatch):
    class DeletingPipeline(StubPipeline):
        def preprocess(self, source):
            with SessionLocal.begin() as session:
                session.execute(delete(Receipt).where(Receipt.receipt_id == receipt_id))
            return b"test-image"

        def recognize(self, image):
            pytest.fail("OCR must not run after receipt deletion")

    monkeypatch.setattr(jobs, "get_receipt_pipeline", DeletingPipeline)
    jobs.process_receipt(str(receipt_id))
    with SessionLocal() as session:
        assert session.get(Receipt, receipt_id) is None


def test_save_failure_sets_failed_without_partial_result(receipt_id, monkeypatch):
    class InvalidResultPipeline(StubPipeline):
        def parse(self, raw_text):
            return ReceiptProcessingResult(
                items=(
                    ReceiptItemCreateRequest(
                        raw_name="Invalid", quantity=1, category_id=uuid4()
                    ),
                )
            )

    monkeypatch.setattr(jobs, "get_receipt_pipeline", InvalidResultPipeline)
    with pytest.raises(IntegrityError):
        jobs.process_receipt(str(receipt_id))
    assert processing_status(receipt_id) == ProcessingStatus.FAILED
    assert item_ids(receipt_id) == set()
    with SessionLocal() as session:
        assert session.get(Receipt, receipt_id).processing_result_saved_at is None


def test_failure_reporting_preserves_original_exception(receipt_id, monkeypatch):
    class FailingPipeline(StubPipeline):
        def preprocess(self, source):
            raise RuntimeError("Original pipeline error")

    def fail_to_record(self, receipt_id, error=None, processing_version=1):
        assert isinstance(error, RuntimeError)
        raise OSError("Database unavailable")

    monkeypatch.setattr(jobs, "get_receipt_pipeline", FailingPipeline)
    monkeypatch.setattr(ReceiptProcessingService, "mark_failed", fail_to_record)
    with pytest.raises(RuntimeError, match="Original pipeline error"):
        jobs.process_receipt(str(receipt_id))


def test_parallel_result_saves_are_idempotent(receipt_id):
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    barrier = Barrier(2)

    def save():
        barrier.wait(timeout=5)
        return ReceiptProcessingService(SessionLocal).save_result(
            receipt_id, make_result()
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(save) for _ in range(2)]
        outcomes = [future.result(timeout=10) for future in futures]
    assert set(outcomes) == {
        SaveProcessingOutcome.SAVED,
        SaveProcessingOutcome.ALREADY_SAVED,
    }
    assert len(item_ids(receipt_id)) == 2


@pytest.mark.parametrize(
    ("error_type", "expected_code"),
    [
        (RuntimeError, "processing_failed"),
        (OcrConfigurationError, "ocr_not_configured"),
        (OcrRecognitionError, "ocr_failed"),
        (ObjectStorageError, "image_storage_unavailable"),
        (ReceiptProcessingConflictError, "processing_conflict"),
    ],
)
def test_processing_error_does_not_store_exception_text(
    receipt_id, monkeypatch, error_type, expected_code
):
    original_error = error_type(
        "Traceback: password=secret-test-value; internal_host=database.private"
    )

    class FailingPipeline(StubPipeline):
        def preprocess(self, source):
            raise original_error

    monkeypatch.setattr(jobs, "get_receipt_pipeline", FailingPipeline)
    with pytest.raises(error_type) as caught:
        jobs.process_receipt(str(receipt_id))
    assert caught.value is original_error
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.FAILED
        assert receipt.processing_error_code == expected_code
        assert receipt.processing_error_message
        for forbidden in ("secret-test-value", "database.private", "Traceback"):
            assert forbidden not in receipt.processing_error_message
        assert receipt.processing_result_saved_at is None
        assert receipt.raw_ocr_text is None


def test_receipt_api_returns_only_safe_processing_error(
    receipt_id, client, monkeypatch
):
    service = ReceiptProcessingService(SessionLocal)
    assert service.start_processing(receipt_id) is not None
    error = RuntimeError("SECRET-DIAGNOSTIC Traceback internal SQL")
    assert service.mark_failed(receipt_id, error)
    with SessionLocal() as session:
        user = session.get(Receipt, receipt_id).user
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    expected = get_safe_processing_error(error)
    for url in (f"/api/receipts/{receipt_id}", "/api/receipts"):
        response = client.get(url)
        assert response.status_code == 200
        body = response.json()
        receipt_body = body["items"][0] if url == "/api/receipts" else body
        assert receipt_body["processing_status"] == "failed"
        assert receipt_body["processing_error_code"] == expected.code
        assert receipt_body["processing_error_message"] == expected.message
        for forbidden in ("SECRET-DIAGNOSTIC", "Traceback", "internal SQL", "exc_info"):
            assert forbidden not in response.text
        assert "traceback" not in receipt_body


def test_new_processing_attempt_clears_previous_error(receipt_id):
    service = ReceiptProcessingService(SessionLocal)
    assert service.start_processing(receipt_id) is not None
    assert service.mark_failed(receipt_id, RuntimeError("First failure"))
    set_processing_status(receipt_id, ProcessingStatus.QUEUED)
    assert service.start_processing(receipt_id) is not None
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.PREPROCESSING
        assert receipt.processing_error_code is None
        assert receipt.processing_error_message is None


def test_successful_save_clears_previous_error(receipt_id):
    service = ReceiptProcessingService(SessionLocal)
    assert service.start_processing(receipt_id) is not None
    assert service.mark_failed(receipt_id, RuntimeError("Earlier failure"))
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    assert service.save_result(receipt_id, make_result()) == SaveProcessingOutcome.SAVED
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.receipt_status == ReceiptReviewStatus.NEEDS_REVIEW
        assert receipt.processing_error_code is None
        assert receipt.processing_error_message is None


def test_late_error_does_not_overwrite_saved_result(receipt_id):
    set_processing_status(receipt_id, ProcessingStatus.PARSING)
    service = ReceiptProcessingService(SessionLocal)
    service.save_result(receipt_id, make_result())
    assert not service.mark_failed(receipt_id, RuntimeError("Late failure"))
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.receipt_status == ReceiptReviewStatus.NEEDS_REVIEW
        assert receipt.processing_error_code is None
        assert receipt.processing_error_message is None


def test_error_and_status_roll_back_together(receipt_id, monkeypatch):
    service = ReceiptProcessingService(SessionLocal)
    assert service.start_processing(receipt_id) is not None
    from backend.app.services.receipt import receipt_processing_service

    original = receipt_processing_service.record_processing_failure

    def fail_before_commit(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("Failure before commit")

    monkeypatch.setattr(
        receipt_processing_service, "record_processing_failure", fail_before_commit
    )
    with pytest.raises(RuntimeError, match="Failure before commit"):
        service.mark_failed(receipt_id, RuntimeError("OCR failure"))
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_status == ProcessingStatus.PREPROCESSING
        assert receipt.processing_error_code is None
        assert receipt.processing_error_message is None


def test_mark_failed_without_exception_uses_generic_message(receipt_id):
    service = ReceiptProcessingService(SessionLocal)
    assert service.start_processing(receipt_id) is not None
    assert service.mark_failed(receipt_id)
    with SessionLocal() as session:
        receipt = session.get(Receipt, receipt_id)
        assert receipt.processing_error_code == "processing_failed"
        assert (
            receipt.processing_error_message == get_safe_processing_error(None).message
        )
