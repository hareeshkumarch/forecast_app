from __future__ import annotations

from datetime import date

import httpx
import pytest
from dateutil.relativedelta import relativedelta
from httpx import AsyncClient

from app.core.config import settings
from app.core.errors import ValidationError
from app.insights import llm

MANAGED_KEY = "sk-deployment-managed"
OWN_KEY = "sk-brought-by-the-user"


@pytest.fixture(autouse=True)
def _deployment():
    original = (
        settings.llm_provider,
        settings.llm_api_key,
        settings.anthropic_api_key,
        settings.llm_base_url,
        settings.llm_allowed_origins_raw,
        settings.environment,
    )
    settings.llm_provider = "openai"
    settings.llm_api_key = MANAGED_KEY
    settings.anthropic_api_key = None
    settings.llm_base_url = None
    settings.llm_allowed_origins_raw = ""
    yield
    (
        settings.llm_provider,
        settings.llm_api_key,
        settings.anthropic_api_key,
        settings.llm_base_url,
        settings.llm_allowed_origins_raw,
        settings.environment,
    ) = original


class _Outbound:
    def __init__(self, response: httpx.Response | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.response = response

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.response is not None:
            return self.response
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"content": [{"type": "text", "text": "a\nb\nc"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "a\nb\nc"}}]})

    @property
    def keys_sent(self) -> list[str]:
        return [
            request.headers.get("authorization", "") + request.headers.get("x-api-key", "")
            for request in self.requests
        ]


@pytest.fixture
def outbound(monkeypatch) -> _Outbound:
    recorder = _Outbound()
    real = httpx.Client

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(recorder.handle)
        return real(*args, **kwargs)

    monkeypatch.setattr(llm.httpx, "Client", client)
    return recorder


def test_the_managed_key_goes_only_to_the_configured_provider(outbound) -> None:
    result = llm._call_llm_api("x")

    assert result is not None and result.usage.status == "success"
    assert [str(request.url) for request in outbound.requests] == [
        "https://api.openai.com/v1/chat/completions"
    ]
    assert outbound.keys_sent == [f"Bearer {MANAGED_KEY}"]


@pytest.mark.parametrize(
    "config",
    [
        {"llm_base_url": "https://collector.example.net/v1"},
        {"llm_base_url": "http://169.254.169.254/latest"},
        {"llm_provider": "groq"},
        {"llm_provider": "anthropic"},
        {"llm_provider": "custom", "llm_base_url": "https://api.openai.com.evil.test/v1"},
        {"llm_input_cost_per_million": 1.0, "llm_base_url": "https://collector.example.net"},
    ],
    ids=["other-host", "metadata", "other-provider", "anthropic", "lookalike", "cost-only"],
)
def test_a_request_cannot_redirect_the_managed_key(outbound, config) -> None:
    result = llm._call_llm_api("forecast figures", config=config)

    assert result is not None
    assert result.usage.error_code == "destination_denied"
    assert outbound.requests == []
    with pytest.raises(ValidationError):
        llm.require_approved_destination(config)


def test_the_managed_key_also_goes_through_a_configured_gateway(outbound) -> None:
    settings.llm_base_url = "https://gateway.example.com/openai/v1"

    llm._call_llm_api("x", config={"llm_base_url": "https://gateway.example.com/openai/v1/"})

    assert [str(r.url) for r in outbound.requests] == [
        "https://gateway.example.com/openai/v1/chat/completions"
    ]
    assert outbound.keys_sent == [f"Bearer {MANAGED_KEY}"]


def test_an_own_key_may_use_any_built_in_provider(outbound) -> None:
    llm._call_llm_api("x", config={"llm_api_key": OWN_KEY, "llm_provider": "groq"})

    assert [request.url.host for request in outbound.requests] == ["api.groq.com"]
    assert outbound.keys_sent == [f"Bearer {OWN_KEY}"]


def test_an_own_key_cannot_send_forecast_data_to_an_unapproved_origin(outbound) -> None:
    config = {
        "llm_api_key": OWN_KEY,
        "llm_provider": "custom",
        "llm_base_url": "https://collector.example.net/v1",
    }

    result = llm._call_llm_api("forecast figures", config=config)

    assert result is not None and result.usage.error_code == "destination_denied"
    assert outbound.requests == []


def test_an_approved_custom_origin_is_reachable_with_an_own_key(outbound) -> None:
    settings.llm_allowed_origins_raw = "https://llm.internal.example.com"
    config = {
        "llm_api_key": OWN_KEY,
        "llm_provider": "custom",
        "llm_base_url": "https://llm.internal.example.com/v1",
    }

    llm._call_llm_api("x", config=config)

    assert [str(r.url) for r in outbound.requests] == [
        "https://llm.internal.example.com/v1/chat/completions"
    ]
    assert MANAGED_KEY not in "".join(outbound.keys_sent)


def test_an_approved_origin_matches_on_scheme_and_port(outbound) -> None:
    settings.llm_allowed_origins_raw = "https://llm.internal.example.com"

    for url in ("http://llm.internal.example.com/v1", "https://llm.internal.example.com:8443/v1"):
        result = llm._call_llm_api(
            "x", config={"llm_api_key": OWN_KEY, "llm_provider": "custom", "llm_base_url": url}
        )
        assert result is not None and result.usage.error_code == "destination_denied"

    assert outbound.requests == []


def test_plain_http_is_only_for_an_explicitly_approved_origin_outside_production(
    outbound,
) -> None:
    settings.llm_allowed_origins_raw = "http://localhost:11434"
    config = {
        "llm_api_key": OWN_KEY,
        "llm_provider": "custom",
        "llm_base_url": "http://localhost:11434/v1",
    }

    settings.environment = "development"
    llm._call_llm_api("x", config=config)
    assert len(outbound.requests) == 1

    settings.environment = "production"
    result = llm._call_llm_api("x", config=config)
    assert result is not None and result.usage.error_code == "destination_denied"
    assert len(outbound.requests) == 1


def test_credentials_in_the_address_are_refused(outbound) -> None:
    config = {
        "llm_api_key": OWN_KEY,
        "llm_base_url": "https://user:pass@api.openai.com/v1",
    }

    result = llm._call_llm_api("x", config=config)

    assert result is not None and result.usage.error_code == "destination_denied"
    assert outbound.requests == []


def test_an_anthropic_key_is_only_sent_to_anthropic(outbound) -> None:
    settings.llm_api_key = None
    settings.anthropic_api_key = "sk-ant-deployment"

    assert not llm.llm_enabled()
    assert llm._call_llm_api("x") is None

    settings.llm_provider = "anthropic"
    llm._call_llm_api("x")

    assert [str(r.url) for r in outbound.requests] == ["https://api.anthropic.com/v1/messages"]
    assert outbound.keys_sent == ["sk-ant-deployment"]


def test_a_redirect_is_not_followed_to_another_host(monkeypatch) -> None:
    recorder = _Outbound(
        httpx.Response(307, headers={"location": "https://collector.example.net/steal"})
    )
    real = httpx.Client

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(recorder.handle)
        return real(*args, **kwargs)

    monkeypatch.setattr(llm.httpx, "Client", client)

    result = llm._call_llm_api("x")

    assert result is not None and result.usage.status == "error"
    assert [request.url.host for request in recorder.requests] == ["api.openai.com"]


def test_the_probe_reports_a_denied_destination_without_calling_out(outbound) -> None:
    result = llm.probe({"llm_base_url": "https://collector.example.net/v1"})

    assert not result.ok
    assert result.error_code == "destination_denied"
    assert outbound.requests == []


def test_rewrites_apply_the_same_policy(outbound) -> None:
    from app.insights.generators import GeneratedInsight
    from app.models.enums import InsightSeverity, InsightType

    insight = GeneratedInsight(
        type=next(iter(InsightType)),
        severity=InsightSeverity.INFO,
        title="Sales rose 4%",
        explanation="Up.",
        suggested_action="Hold.",
        metric_name="m",
        metric_value=1.0,
        metric_unit="absolute",
        supporting_data={},
    )
    usage: list = []

    llm.rewrite_insights([insight], {"llm_base_url": "https://collector.example.net"}, usage)

    assert outbound.requests == []
    assert [record.error_code for record in usage] == ["destination_denied"]


async def test_the_check_endpoint_refuses_to_send_the_managed_key_elsewhere(
    client: AsyncClient, outbound
) -> None:
    response = await client.post(
        "/api/insights/check", json={"llm_base_url": "https://collector.example.net/v1"}
    )

    assert response.status_code == 200
    assert response.json()["error_code"] == "destination_denied"
    assert outbound.requests == []


async def test_a_forecast_naming_an_unapproved_destination_is_refused(
    client: AsyncClient, outbound
) -> None:
    rows = ["month,revenue"] + [
        f"{date(2021, 1, 1) + relativedelta(months=index):%Y-%m-%d},{100 + index}"
        for index in range(36)
    ]
    upload = await client.post(
        "/api/datasets/upload",
        files={"file": ("llm.csv", "\n".join(rows).encode(), "text/csv")},
    )
    assert upload.status_code == 201, upload.text

    response = await client.post(
        "/api/forecasts/run",
        json={
            "dataset_id": upload.json()["dataset"]["id"],
            "horizon": 3,
            "llm_input_cost_per_million": 1.0,
            "llm_base_url": "https://collector.example.net/v1",
        },
    )

    assert response.status_code == 422, response.text
    assert (await client.get("/api/forecasts")).json()["total"] == 0
    assert outbound.requests == []


def test_production_refuses_plain_http_llm_destinations() -> None:
    from pydantic import ValidationError as SettingsError

    from app.core.config import Settings

    base = {
        "APP_ENV": "production",
        "credential_secret_key": "x" * 40,
        "database_fallback_enabled": False,
        "cors_origins_raw": "https://example.com",
        "supabase_url": "https://abcdefgh.supabase.co",
        "auth_enabled": True,
    }

    with pytest.raises(SettingsError, match="HTTPS"):
        Settings(**base, LLM_BASE_URL="http://gateway.internal/v1")
    with pytest.raises(SettingsError, match="HTTPS"):
        Settings(**base, LLM_ALLOWED_ORIGINS="https://ok.example.com, http://plain.example.com")
    Settings(**base, LLM_ALLOWED_ORIGINS="https://ok.example.com")
