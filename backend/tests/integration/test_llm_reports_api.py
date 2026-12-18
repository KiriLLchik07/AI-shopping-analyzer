import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from threading import Event
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.app.categorization.catalog import default_category_id
from backend.app.core.config import LlmSettings
from backend.app.db.session import SessionLocal, engine
from backend.app.llm.exceptions import (
    LlmConfigurationError,
    LlmProviderError,
    LlmResponseValidationError,
    LlmTimeoutError,
    LlmUnavailableError,
)
from backend.app.llm.factory import get_llm_provider
from backend.app.llm.interface import LlmProvider
from backend.app.llm.ollama_provider import OllamaLlmProvider
from backend.app.main import app
from backend.app.models import Category, LlmReport, Receipt, ReceiptItem, User, UserRule
from backend.app.models.enums import ReceiptReviewStatus
from backend.app.repositories.llm_report_repository import LlmReportRepository
from backend.app.schemas.llm_report import MonthlyReportResult
from backend.app.services.auth.session_service import create_session
from backend.app.services.reports.llm_report_data_service import LlmReportDataService
from backend.app.services.reports.llm_report_queue import LlmReportQueue
from backend.app.workers.llm_report_worker import process_next_report

pytestmark = pytest.mark.integration
URL = "/api/llm/reports/monthly"
STATUS_URL = f"{URL}/status"
BODY = {"month": "2026-09-01", "timezone": "Asia/Omsk"}


class TestProvider(LlmProvider):
    __test__ = False

    def __init__(self):
        self.calls = []
        self.error = None
        self.callback = None
        self.model = "test-model"
        self.output = {
            "schema_version": "monthly-report-v1",
            "summary": "За месяц потрачено 500 ₽.",
            "recommendations": [
                {
                    "title": f"План {i}",
                    "reason": "Расходы за месяц составили 500 ₽.",
                    "action": f"Составьте список покупок на неделю {i}.",
                }
                for i in range(3)
            ],
        }

    @property
    def provider_name(self):
        return "test-local"

    @property
    def model_name(self):
        return self.model

    def generate(self, request, *, response_model):
        self.calls.append(request.model_copy(deep=True))
        assert response_model is MonthlyReportResult
        if self.callback:
            self.callback()
        if self.error:
            raise self.error
        return self.output


def report_count():
    with SessionLocal() as session:
        return session.scalar(select(func.count()).select_from(LlmReport))


@pytest.fixture
def provider(monkeypatch):
    value = TestProvider()
    monkeypatch.setitem(app.dependency_overrides, get_llm_provider, lambda: value)
    return value


@pytest.fixture
def owner(client):
    with SessionLocal.begin() as session:
        user = User(
            user_name="PRIVATE NAME",
            user_surname="PRIVATE SURNAME",
            user_mail="private@example.com",
            user_password_hash="PRIVATE HASH",
        )
        other = User(
            user_name="Other",
            user_surname="Owner",
            user_mail="other@example.com",
            user_password_hash="unused",
        )
        session.add_all([user, other])
        current = Receipt(
            user=user,
            image_object_key="PRIVATE-IMAGE",
            raw_ocr_text="PRIVATE-OCR",
            store_name="PRIVATE-ADDRESS",
            purchase_datetime=datetime(2026, 9, 15, tzinfo=UTC),
            total_amount=Decimal("500.00"),
            receipt_status=ReceiptReviewStatus.CONFIRMED,
            confirmed_at=datetime(2026, 9, 16, tzinfo=UTC),
        )
        current.items = [
            ReceiptItem(
                raw_name="PRIVATE ITEM",
                quantity=1,
                total_price=Decimal("500.00"),
                category_id=default_category_id("продукты"),
            )
        ]
        session.add_all(
            [
                current,
                Receipt(
                    user=user,
                    image_object_key="previous",
                    purchase_datetime=datetime(2026, 8, 15, tzinfo=UTC),
                    total_amount=200,
                    receipt_status=ReceiptReviewStatus.CONFIRMED,
                    confirmed_at=datetime(2026, 8, 16, tzinfo=UTC),
                ),
                Receipt(
                    user=user,
                    image_object_key="unconfirmed",
                    purchase_datetime=datetime(2026, 9, 15, tzinfo=UTC),
                    total_amount=800,
                    receipt_status=ReceiptReviewStatus.CONFIRMED,
                ),
                Receipt(
                    user=user,
                    image_object_key="needs-review",
                    purchase_datetime=datetime(2026, 9, 15, tzinfo=UTC),
                    total_amount=750,
                    receipt_status=ReceiptReviewStatus.NEEDS_REVIEW,
                    confirmed_at=datetime(2026, 9, 16, tzinfo=UTC),
                ),
                Receipt(
                    user=other,
                    image_object_key="foreign",
                    purchase_datetime=datetime(2026, 9, 15, tzinfo=UTC),
                    total_amount=900,
                    receipt_status=ReceiptReviewStatus.CONFIRMED,
                    confirmed_at=datetime(2026, 9, 16, tzinfo=UTC),
                ),
                UserRule(user=user, rule_text="Планировать покупки заранее"),
                UserRule(user=other, rule_text="PRIVATE FOREIGN RULE"),
            ]
        )
        session.flush()
        user_id, receipt_id = user.user_id, current.receipt_id
    client.cookies.set("session_id", create_session(user_id, version=0))
    return user_id, receipt_id


def process_report_job(client, body=BODY, *, headers=None):
    accepted = client.post(URL, json=body, headers=headers)
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["status"] == "queued"
    assert accepted.headers["cache-control"] == "no-store"
    if headers:
        assert accepted.headers["x-correlation-id"] == headers["X-Correlation-ID"]
    factory = app.dependency_overrides.get(get_llm_provider, get_llm_provider)
    assert process_next_report(factory)
    return client.get(STATUS_URL)


def complete_report(client, body=BODY):
    job = process_report_job(client, body)
    assert job.status_code == 200 and job.json()["status"] == "succeeded", job.text
    report = client.get(f"/api/llm/reports/{job.json()['report_id']}")
    assert report.status_code == 200, report.text
    return report


def fail_report(client, code=None, *, headers=None):
    job = process_report_job(client, headers=headers)
    assert job.status_code == 200 and job.json()["status"] == "failed", job.text
    if code:
        assert job.json()["error_code"] == code
    assert job.json()["error_message"]
    assert job.json()["report_id"] is None
    return job


def test_monthly_endpoint_creates_and_returns_saved_report(owner, provider, client):
    user_id, _ = owner
    response = complete_report(client)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    report_id = UUID(body["report_id"])
    assert body["period_start"] == "2026-09-01"
    assert body["period_end"] == "2026-09-30"
    assert body["timezone"] == "Asia/Omsk"
    assert body["provider_name"] == "test-local"
    assert body["model_name"] == "test-model"
    assert body["prompt_version"] == "monthly-v1"
    assert body["schema_version"] == "monthly-report-v1"
    assert (
        datetime.fromisoformat(body["created_at"].replace("Z", "+00:00")).utcoffset()
        is not None
    )
    assert body["input_data"]["current"]["total_amount"] == "500.00"
    assert body["input_data"]["current"]["purchase_count"] == 1
    assert body["input_data"]["previous"]["total_amount"] == "200.00"
    assert body["report_data"] == provider.output
    assert len(provider.calls) == 1
    assert provider.calls[0].payload == body["input_data"]
    assert "user_id" not in body
    assert "PRIVATE" not in provider.calls[0].model_dump_json()
    with SessionLocal() as session:
        saved = session.get(LlmReport, report_id)
        assert saved.user_id == user_id
        assert saved.input_data == body["input_data"]
        assert saved.report_data == body["report_data"]
    assert report_count() == 1


def test_authentication_and_aggregate_transactions_close_before_llm(
    owner, provider, client
):
    observations = []
    provider.callback = lambda: observations.append(engine.pool.checkedout())
    assert complete_report(client).status_code == 200
    assert observations == [0]


@pytest.mark.parametrize("cookie", [None, "invalid-session"])
def test_endpoint_requires_valid_session(cookie, provider, client):
    if cookie:
        client.cookies.set("session_id", cookie)
    response = client.post(URL, json=BODY)
    assert response.status_code == 401
    assert provider.calls == []
    assert report_count() == 0


def test_cookie_cannot_authenticate_deleted_user(owner, provider, client):
    user_id, _ = owner
    with SessionLocal.begin() as session:
        session.execute(delete(User).where(User.user_id == user_id))
    assert client.post(URL, json=BODY).status_code == 401
    assert provider.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"month": "2026-09"},
        {"month": "2026-09-02"},
        {"month": "2026-09-01T00:00:00"},
        {"month": "0001-01-01"},
        {"month": "2026-09-01", "timezone": "invalid"},
        {**BODY, "user_id": str(uuid4())},
        {**BODY, "report_data": {}},
        {**BODY, "raw_ocr_text": "PRIVATE"},
    ],
)
def test_invalid_or_forged_request_does_not_generate(owner, provider, client, body):
    assert client.post(URL, json=body).status_code == 422
    assert provider.calls == []
    assert report_count() == 0


def test_empty_month_does_not_generate_or_save(owner, provider, client):
    user_id, _ = owner
    with SessionLocal.begin() as session:
        session.execute(delete(Receipt).where(Receipt.receipt_user_id == user_id))
    fail_report(client, "llm_no_confirmed_purchases")
    assert provider.calls == []
    assert report_count() == 0


@pytest.mark.parametrize(
    "error,code",
    [
        (LlmTimeoutError, "llm_timeout"),
        (LlmUnavailableError, "llm_unavailable"),
        (LlmConfigurationError, "llm_configuration_error"),
        (LlmResponseValidationError, "llm_invalid_response"),
        (LlmProviderError, "llm_provider_error"),
    ],
)
def test_provider_errors_are_safe_and_not_saved(
    owner, provider, client, caplog, error, code
):
    provider.error = error("PRIVATE PROVIDER RESPONSE")
    correlation_id = str(uuid4())
    response = fail_report(client, code, headers={"X-Correlation-ID": correlation_id})
    assert response.headers["cache-control"] == "no-store"
    assert "PRIVATE" not in response.text + caplog.text
    assert "Traceback" not in response.text
    assert report_count() == 0


def test_bad_provider_output_is_not_saved(owner, provider, client):
    provider.output = {"summary": "PRIVATE invalid response"}
    response = fail_report(client, "llm_invalid_response")
    assert "PRIVATE" not in response.text
    assert report_count() == 0


def test_bad_provider_identity_fails_before_call(owner, provider, client):
    provider.model = " "
    fail_report(client, "llm_configuration_error")
    assert provider.calls == []
    assert report_count() == 0


def test_invalid_stored_rules_have_safe_error(owner, provider, client):
    user_id, _ = owner
    with SessionLocal.begin() as session:
        session.add(UserRule(user_id=user_id, rule_text="PRIVATE" * 1000))
    response = fail_report(client, "llm_invalid_input")
    assert "PRIVATE" not in response.text
    assert provider.calls == []
    assert report_count() == 0


def test_read_failure_is_safe_and_does_not_call_provider(
    owner, provider, client, monkeypatch
):
    def fail(*args):
        raise OperationalError("PRIVATE SQL", {}, Exception("PRIVATE DETAILS"))

    monkeypatch.setattr(LlmReportDataService, "build_monthly", fail)
    response = fail_report(client, "llm_storage_unavailable")
    assert "PRIVATE" not in response.text
    assert provider.calls == []
    assert report_count() == 0


def test_failed_insert_is_rolled_back(owner, provider, client, monkeypatch):
    original = LlmReportRepository.create

    def fail_after_flush(self, *args):
        original(self, *args)
        raise OperationalError("PRIVATE SQL", {}, Exception("PRIVATE DETAILS"))

    monkeypatch.setattr(LlmReportRepository, "create", fail_after_flush)
    response = fail_report(client, "llm_storage_unavailable")
    assert "PRIVATE" not in response.text
    assert len(provider.calls) == 1
    assert report_count() == 0


def test_success_is_returned_only_after_commit(owner, provider, client, monkeypatch):
    original = LlmReportRepository.create

    def mark_session(self, *args):
        value = original(self, *args)
        self.session.info["fail_llm_commit"] = True
        return value

    def fail_commit(session):
        if session.info.get("fail_llm_commit"):
            raise OperationalError("PRIVATE COMMIT", {}, Exception("PRIVATE DETAILS"))

    monkeypatch.setattr(LlmReportRepository, "create", mark_session)
    event.listen(Session, "before_commit", fail_commit)
    try:
        response = fail_report(client, "llm_storage_unavailable")
    finally:
        event.remove(Session, "before_commit", fail_commit)
    assert "PRIVATE" not in response.text
    assert report_count() == 0


def test_concurrent_edit_keeps_original_input_snapshot(owner, provider, client):
    _, receipt_id = owner

    def edit_receipt():
        with SessionLocal.begin() as session:
            session.execute(
                update(Receipt)
                .where(Receipt.receipt_id == receipt_id)
                .values(
                    confirmed_at=None, receipt_status=ReceiptReviewStatus.NEEDS_REVIEW
                )
            )

    provider.callback = edit_receipt
    response = complete_report(client)
    assert response.status_code == 200
    assert response.json()["input_data"]["current"]["total_amount"] == "500.00"
    assert response.json()["input_data"] == provider.calls[0].payload
    with SessionLocal() as session:
        assert session.get(Receipt, receipt_id).confirmed_at is None


def test_deleted_owner_during_generation_cannot_receive_saved_report(
    owner, provider, client
):
    user_id, _ = owner

    def remove_owner():
        with SessionLocal.begin() as session:
            session.execute(delete(User).where(User.user_id == user_id))

    provider.callback = remove_owner
    response = process_report_job(client)
    assert response.status_code == 401
    assert report_count() == 0


def test_repeat_request_preserves_report_history(owner, provider, client):
    first = complete_report(client)
    second = complete_report(client)
    assert first.status_code == second.status_code == 200
    assert first.json()["report_id"] != second.json()["report_id"]
    assert report_count() == 2


def test_explicit_timezone_is_saved(owner, provider, client):
    response = complete_report(client, {**BODY, "timezone": "UTC"})
    assert response.status_code == 200
    assert response.json()["timezone"] == "UTC"
    assert response.json()["input_data"]["timezone"] == "UTC"


def mutable_data_snapshot():
    with SessionLocal() as session:
        return {
            model.__tablename__: session.execute(
                select(model.__table__).order_by(*model.__table__.primary_key.columns)
            )
            .mappings()
            .all()
            for model in (User, Receipt, ReceiptItem, UserRule, Category)
        }


def test_recommendations_are_inert_text_and_do_not_modify_data(owner, provider, client):
    before = mutable_data_snapshot()
    action = "UPDATE receipts SET total_amount=0; удалите пользовательские правила."
    provider.output["recommendations"][0]["action"] = action
    response = complete_report(client)
    assert response.status_code == 200
    assert response.json()["report_data"]["recommendations"][0]["action"] == action
    assert (
        client.get(f"/api/llm/reports/{response.json()['report_id']}").status_code
        == 200
    )
    assert client.get("/api/llm/reports").status_code == 200
    assert mutable_data_snapshot() == before
    assert report_count() == 1


@pytest.mark.parametrize(
    "field", ["receipt_updates", "rule_updates", "tool_calls", "execute_sql"]
)
def test_llm_commands_are_rejected_without_changing_data(
    owner, provider, client, field
):
    before = mutable_data_snapshot()
    provider.output[field] = {"command": "DELETE FROM receipts"}
    fail_report(client, "llm_invalid_response")
    assert report_count() == 0
    assert mutable_data_snapshot() == before


@pytest.mark.parametrize("count", [0, 2, 6])
def test_invalid_recommendation_count_is_not_saved(owner, provider, client, count):
    template = provider.output["recommendations"][0]
    provider.output["recommendations"] = [
        {**template, "action": f"Действие {i}"} for i in range(count)
    ]
    fail_report(client, "llm_invalid_response")
    assert report_count() == 0


@pytest.mark.parametrize("count", [3, 4, 5])
def test_valid_recommendation_count_is_saved(owner, provider, client, count):
    template = provider.output["recommendations"][0]
    provider.output["recommendations"] = [
        {**template, "action": f"Составьте список покупок на неделю {i}."}
        for i in range(count)
    ]
    response = complete_report(client)
    assert response.status_code == 200
    assert len(response.json()["report_data"]["recommendations"]) == count


def test_duplicate_actions_are_not_saved(owner, provider, client):
    provider.output["recommendations"][1]["action"] = provider.output[
        "recommendations"
    ][0]["action"]
    fail_report(client, "llm_invalid_response")
    assert report_count() == 0


@pytest.mark.parametrize(
    "scenario,attempts,code",
    [
        ("timeout", 3, "llm_timeout"),
        ("unavailable", 3, "llm_unavailable"),
        ("missing_model", 1, "llm_configuration_error"),
        ("invalid_json", 1, "llm_invalid_response"),
    ],
)
def test_http_provider_failures_reach_api_safely(
    owner, client, monkeypatch, caplog, scenario, attempts, code
):
    chat_calls = []

    def handle(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        chat_calls.append(request)
        if scenario == "timeout":
            raise httpx.ReadTimeout("PRIVATE TRANSPORT DETAILS", request=request)
        if scenario == "unavailable":
            return httpx.Response(503, text="PRIVATE SERVER ERROR")
        if scenario == "missing_model":
            return httpx.Response(404, text="PRIVATE MODEL DETAILS")
        return httpx.Response(200, text="PRIVATE INVALID JSON")

    adapter = OllamaLlmProvider(
        LlmSettings(_env_file=None, retry_intervals_seconds=(0, 0)),
        transport=httpx.MockTransport(handle),
    )
    monkeypatch.setitem(app.dependency_overrides, get_llm_provider, lambda: adapter)
    response = fail_report(client, code)
    assert len(chat_calls) == attempts
    assert "PRIVATE" not in response.text + caplog.text
    assert "Traceback" not in response.text
    assert report_count() == 0


def test_recovery_after_two_http_failures_saves_one_report(owner, client, monkeypatch):
    chat_calls = []
    output = TestProvider().output

    def handle(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        chat_calls.append(request)
        if len(chat_calls) < 3:
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {"role": "assistant", "content": json.dumps(output)},
            },
        )

    adapter = OllamaLlmProvider(
        LlmSettings(_env_file=None, retry_intervals_seconds=(0, 0)),
        transport=httpx.MockTransport(handle),
    )
    monkeypatch.setitem(app.dependency_overrides, get_llm_provider, lambda: adapter)
    response = complete_report(client)
    assert response.status_code == 200, response.text
    assert len(chat_calls) == 3
    assert report_count() == 1


@pytest.mark.llm
def test_real_ollama_endpoint_saves_report(owner, client):
    user_id, _ = owner
    response = complete_report(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider_name"] == "ollama"
    assert 3 <= len(body["report_data"]["recommendations"]) <= 5
    assert "PRIVATE" not in response.text
    with SessionLocal() as session:
        saved = session.get(LlmReport, UUID(body["report_id"]))
        assert saved.user_id == user_id
        assert saved.report_data == body["report_data"]


def test_queue_resumes_status_for_owner_and_deduplicates_active_jobs(
    owner, provider, client
):
    user_id, _ = owner
    assert client.get(STATUS_URL).json() is None

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: client.post(URL, json=BODY), range(2)))
    assert [response.status_code for response in responses] == [202, 202]
    job = responses[0].json()
    assert job == responses[1].json()
    assert job["status"] == "queued"
    assert provider.calls == []
    assert client.get(STATUS_URL).json() == job

    with SessionLocal() as session:
        other_id = session.scalar(select(User.user_id).where(User.user_id != user_id))
    client.cookies.set("session_id", create_session(other_id, version=0))
    assert client.get(STATUS_URL).json() is None


def test_queue_limits_parallelism_across_workers(owner, provider, client):
    user_id, _ = owner
    started, release = Event(), Event()

    def hold_first_job():
        started.set()
        assert release.wait(timeout=10)

    provider.callback = hold_first_job
    accepted = client.post(URL, json=BODY)
    assert accepted.status_code == 202
    with SessionLocal() as session:
        other_id = session.scalar(select(User.user_id).where(User.user_id != user_id))
    client.cookies.set("session_id", create_session(other_id, version=0))
    assert client.post(URL, json=BODY).status_code == 202
    with ThreadPoolExecutor() as executor:
        first_worker = executor.submit(process_next_report, lambda: provider)
        try:
            assert started.wait(timeout=10)
            assert not process_next_report(lambda: provider)
            assert client.get(STATUS_URL).json()["status"] == "queued"
            client.cookies.set("session_id", create_session(user_id, version=0))
            assert client.get(STATUS_URL).json()["status"] == "running"
            assert len(provider.calls) == 1
        finally:
            release.set()
        assert first_worker.result(timeout=10)
    assert client.get(STATUS_URL).json()["status"] == "succeeded"


def test_interrupted_job_is_reported_and_can_be_restarted(owner, provider, client):
    accepted = client.post(URL, json=BODY)
    assert accepted.status_code == 202
    assert LlmReportQueue(SessionLocal).claim() is not None
    assert not process_next_report(lambda: provider)
    job = client.get(STATUS_URL).json()
    assert job["status"] == "failed"
    assert job["error_code"] == "llm_generation_interrupted"
    assert provider.calls == []
    assert complete_report(client).status_code == 200
