import json
from functools import partial

import httpx
import pytest

from infra import check_ollama


@pytest.mark.parametrize(
    ("vision", "status", "response", "expected", "message"),
    [
        (False, 200, {"capabilities": ["completion"]}, 0, "is available"),
        (True, 200, {"capabilities": ["completion", "vision"]}, 0, "is available"),
        (True, 200, {"capabilities": ["completion"]}, 1, "not a local model"),
        (
            False,
            200,
            {"capabilities": ["completion"], "remote_host": "ollama.com"},
            1,
            "not a local model",
        ),
        (False, 404, {}, 1, "is missing"),
        (False, 0, {}, 1, "cannot reach Ollama"),
    ],
)
def test_checks_the_configured_model(
    vision, status, response, expected, message, monkeypatch, capsys
):
    settings = (
        check_ollama.receipt_vlm_settings if vision else check_ollama.llm_settings
    )

    def handle(request):
        assert request.url.path == "/api/show"
        assert json.loads(request.content) == {"model": settings.model_name}
        if status == 0:
            raise httpx.ConnectError("unreachable")
        return httpx.Response(status, json=response)

    client = partial(httpx.Client, transport=httpx.MockTransport(handle))
    monkeypatch.setattr(httpx, "Client", client)

    assert check_ollama.check_model(vision=vision) == expected
    assert message in capsys.readouterr().out
