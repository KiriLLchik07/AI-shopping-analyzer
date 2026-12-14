from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from pydantic import ValidationError
from rq.timeouts import JobTimeoutException

from backend.app.core.config import Settings, setting
from backend.app.core.receipt_processing_errors import get_safe_processing_error
from backend.app.ocr.exceptions import OcrRecognitionError
from backend.app.storage.exception import ObjectStorageError
from backend.app.workers import retry_policy


@pytest.mark.parametrize("intervals", [(), (10,), (10, 30, 90), (10, 10), (86400,)])
def test_valid_retry_intervals(intervals):
    config = Settings(
        _env_file=None,
        **{
            **setting.model_dump(),
            "receipt_retry_intervals_seconds": intervals,
        },
    )
    assert config.receipt_retry_intervals_seconds == intervals


@pytest.mark.parametrize("intervals", [(0,), (-1,), (30, 10), (86401,), (1,) * 6])
def test_invalid_retry_intervals(intervals):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            **{
                **setting.model_dump(),
                "receipt_retry_intervals_seconds": intervals,
            },
        )


@pytest.mark.parametrize(
    "error, expected",
    [
        (TimeoutError(), True),
        (JobTimeoutException(), True),
        (ConnectionError(), True),
        (httpx.ReadTimeout("timeout"), True),
        (httpx.ConnectError("disconnected"), True),
        (httpx.RemoteProtocolError("disconnected"), True),
        (EndpointConnectionError(endpoint_url="https://storage.test"), True),
        (ValueError("timeout"), False),
        (NotImplementedError(), False),
        (ObjectStorageError("timeout"), False),
    ],
)
def test_error_classification(error, expected):
    assert retry_policy.is_retryable_error(error) is expected


def test_job_timeout_wrapped_by_ocr_is_retryable():
    wrapped = OcrRecognitionError("OCR stopped")
    wrapped.__cause__ = JobTimeoutException("Job timed out")
    assert retry_policy.is_retryable_error(wrapped)
    assert get_safe_processing_error(wrapped).code == "processing_timeout"


@pytest.mark.parametrize(
    "status", [400, 401, 403, 404, 408, 422, 429, 500, 502, 503, 504]
)
def test_http_error_classification(status):
    response = httpx.Response(status, request=httpx.Request("POST", "https://ocr.test"))
    error = httpx.HTTPStatusError(
        "failure", request=response.request, response=response
    )
    assert retry_policy.is_retryable_error(error) is (
        status in {408, 429, 500, 502, 503, 504}
    )


@pytest.mark.parametrize(
    "status, code, expected",
    [
        (503, "Unknown", True),
        (400, "SlowDown", True),
        (400, "RequestTimeout", True),
        (404, "NoSuchKey", False),
        (403, "AccessDenied", False),
    ],
)
@pytest.mark.parametrize("wrapped", [False, True])
def test_storage_error_classification(status, code, expected, wrapped):
    error = ClientError(
        {"ResponseMetadata": {"HTTPStatusCode": status}, "Error": {"Code": code}},
        "GetObject",
    )
    if wrapped:
        wrapper = ObjectStorageError("Storage failure")
        wrapper.__cause__ = error
        error = wrapper
    assert retry_policy.is_retryable_error(error) is expected


@pytest.mark.parametrize(
    "error, retryable", [(TimeoutError(), True), (ValueError(), False)]
)
def test_callback_passes_failure_to_receipt_service(monkeypatch, error, retryable):
    service = Mock()
    monkeypatch.setattr(
        retry_policy, "ReceiptProcessingService", Mock(return_value=service)
    )
    receipt_id = uuid4()
    job = Mock(args=(str(receipt_id), 2))
    retry_policy.receipt_failure_callback(job, Mock(), type(error), error, None)
    service.mark_failed.assert_called_once_with(
        receipt_id, error, 2, retryable=retryable
    )
    job.save.assert_not_called()
