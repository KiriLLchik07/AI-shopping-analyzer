import sys

import httpx

from backend.app.core.config import llm_settings, receipt_vlm_settings


def check_model(*, vision: bool) -> int:
    """Проверяет доступность локальной модели из соответствующего контейнера."""
    worker = "worker" if vision else "llm-worker"
    settings = receipt_vlm_settings if vision else llm_settings
    endpoint = settings.base_url
    model = settings.model_name
    try:
        with httpx.Client(
            base_url=endpoint, timeout=5, trust_env=False, follow_redirects=False
        ) as client:
            response = client.post("/api/show", json={"model": model})
            if response.status_code == 404:
                print(f"{worker}: model {model} is missing. Run ollama pull {model}.")
                return 1
            response.raise_for_status()
            payload = response.json()
    except httpx.RequestError as error:
        print(f"{worker}: cannot reach Ollama at {endpoint} ({type(error).__name__}).")
        return 1
    except (httpx.HTTPStatusError, ValueError):
        print(f"{worker}: invalid Ollama response from {endpoint}.")
        return 1

    required = {"completion", "vision"} if vision else {"completion"}
    capabilities = payload.get("capabilities") if isinstance(payload, dict) else None
    if (
        not isinstance(capabilities, list)
        or payload.get("remote_host")
        or payload.get("remote_model")
        or not required.issubset(
            value for value in capabilities if isinstance(value, str)
        )
    ):
        print(
            f"{worker}: {model} is not a local model with {', '.join(sorted(required))}."
        )
        return 1
    print(f"{worker}: {model} is available at {endpoint}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(check_model(vision=sys.argv[1] == "receipts"))
