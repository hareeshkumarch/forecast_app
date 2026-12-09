from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from time import perf_counter
from urllib.parse import urlsplit

import httpx

from app.core.breaker import CircuitBreaker, breaker, is_transport_failure
from app.core.config import settings
from app.core.errors import ValidationError
from app.core.logging import get_logger
from app.insights.generators import GeneratedInsight

logger = get_logger(__name__)


def provider_breaker(provider: str) -> CircuitBreaker:
    return breaker(
        f"llm:{provider}",
        failure_threshold=settings.llm_breaker_failure_threshold,
        reset_timeout_seconds=settings.llm_breaker_reset_seconds,
    )


@dataclass(slots=True)
class LlmUsageRecord:
    provider: str
    model: str
    status: str
    latency_ms: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: float | None = None
    cost_source: str = "unavailable"
    error_code: str | None = None
    insight_type: str | None = None
    applied: bool = False


@dataclass(slots=True)
class LlmCallResult:
    text: str | None
    usage: LlmUsageRecord


NUMBER_PATTERN = re.compile(r"-?\$?\d[\d,]*\.?\d*[%KMB]?")

EMOJI_PATTERN = re.compile(
    r"[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F680-\U0001F6FF"
    r"\U0001F1E0-\U0001F1FF\U00002700-\U000027BF\U0001F900-\U0001F9FF\U0001FA70-\U0001FAFF]+"
)

SYSTEM_PROMPT = """You rewrite pre-computed business forecasting insights into professional, clear prose.

Absolute rules:
- Never use any emojis or icon characters.
- Never invent, alter, recompute, round or drop any number, percentage or currency figure.
- Reuse every figure exactly as written in the input.
- Do not add figures that are not in the input.
- Keep the same meaning and direction.
- Use plain business language. Avoid model jargon, filler, hype and vague hedging.
- Lead the explanation with the decision-relevant change, then state why it matters.
- Title: at most 6 words. Explanation: exactly 2 short sentences. Action: 1 sentence beginning with a clear verb.

Reply with exactly three lines, no labels, no markdown, no emojis:
line 1 = title
line 2 = explanation
line 3 = suggested action"""

PROVIDER_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "xai": "https://api.x.ai/v1",
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "openrouter": "https://openrouter.ai/api/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
}


def strip_emojis(text: str) -> str:
    return EMOJI_PATTERN.sub("", text).strip()


def _extract_numbers(text: str) -> set[str]:
    return {match.group().strip().rstrip(".") for match in NUMBER_PATTERN.finditer(text)}


def _numbers_preserved(original: str, rewritten: str) -> bool:
    return _extract_numbers(rewritten) == _extract_numbers(original)


ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"


class LlmDestinationDenied(Exception):
    pass


@dataclass(frozen=True, slots=True)
class LlmDestination:
    provider: str
    url: str
    api_key: str
    managed: bool


def _deployment_provider() -> str:
    return (settings.llm_provider or "openai").lower().strip()


def _deployment_key() -> str | None:
    if settings.llm_api_key:
        return settings.llm_api_key
    if _deployment_provider() == "anthropic":
        return settings.anthropic_api_key
    return None


def _origin(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.username is not None or parts.password is not None:
        raise LlmDestinationDenied("Provider addresses cannot carry credentials in the URL.")
    host = (parts.hostname or "").lower()
    if parts.scheme.lower() not in ("http", "https") or not host:
        raise LlmDestinationDenied(f"{url!r} is not an http(s) address.")
    try:
        port = parts.port
    except ValueError as exc:
        raise LlmDestinationDenied(f"{url!r} has an invalid port.") from exc
    return f"{parts.scheme.lower()}://{host}" + (f":{port}" if port else "")


def _configured_origins() -> set[str]:
    entries = [settings.llm_base_url or "", *settings.llm_allowed_origins_raw.split(",")]
    return {_origin(entry) for entry in entries if entry.strip()}


def approved_origins() -> frozenset[str]:
    built_in = {_origin(url) for url in (*PROVIDER_BASE_URLS.values(), ANTHROPIC_BASE_URL)}
    return frozenset(built_in | _configured_origins())


def _base_url_for(provider: str, requested: str | None) -> str:
    if provider == "anthropic":
        return ANTHROPIC_BASE_URL
    if requested:
        return requested
    if provider == _deployment_provider() and settings.llm_base_url:
        return settings.llm_base_url
    default = PROVIDER_BASE_URLS.get(provider)
    if default is None:
        raise LlmDestinationDenied(
            f"The {provider!r} provider has no default address; name an approved base URL."
        )
    return default


def _approve(base_url: str) -> None:
    origin = _origin(base_url)
    if origin not in approved_origins():
        raise LlmDestinationDenied(
            f"{origin} is not an approved LLM destination. An administrator can add it to "
            "LLM_ALLOWED_ORIGINS."
        )
    if origin.startswith("http://") and settings.environment == "production":
        raise LlmDestinationDenied(f"{origin} is not HTTPS; production only calls HTTPS providers.")


def resolve_destination(config: dict[str, object] | None = None) -> LlmDestination | None:
    cfg = config or {}
    own_key = str(cfg.get("llm_api_key") or "").strip()
    provider = resolve_provider(cfg)
    requested = str(cfg.get("llm_base_url") or "").strip() or None

    if own_key:
        base_url = _base_url_for(provider, requested)
        api_key = own_key
    else:
        managed_key = _deployment_key()
        if not managed_key:
            return None
        base_url = _base_url_for(_deployment_provider(), None)
        if provider != _deployment_provider() or (
            requested and requested.rstrip("/") != base_url.rstrip("/")
        ):
            raise LlmDestinationDenied(
                "This deployment's LLM key is only sent to the provider and address it was "
                "configured for. Supply your own key to use another one."
            )
        api_key = managed_key

    _approve(base_url)
    url = (
        f"{ANTHROPIC_BASE_URL}/messages"
        if provider == "anthropic"
        else f"{base_url.rstrip('/')}/chat/completions"
    )
    return LlmDestination(provider=provider, url=url, api_key=api_key, managed=not own_key)


def require_approved_destination(config: dict[str, object] | None) -> None:
    try:
        resolve_destination(config)
    except LlmDestinationDenied as exc:
        raise ValidationError(str(exc), detail={"field": "llm_base_url"}) from exc


DEFAULT_MODELS = {"anthropic": "claude-opus-5"}
FALLBACK_MODEL = "gpt-4o-mini"


def resolve_provider(config: dict[str, object] | None = None) -> str:
    cfg = config or {}
    return str(cfg.get("llm_provider") or settings.llm_provider or "openai").lower().strip()


def resolve_model(config: dict[str, object] | None = None) -> str:
    cfg = config or {}
    return str(
        cfg.get("llm_model")
        or settings.llm_model
        or DEFAULT_MODELS.get(resolve_provider(config), FALLBACK_MODEL)
    )


def _non_negative_int(value: object) -> int | None:
    if not isinstance(value, int | float | str):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _non_negative_float(value: object) -> float | None:
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _usage_record(
    *,
    provider: str,
    model: str,
    payload: dict[str, object],
    latency_ms: float,
    config: dict[str, object],
) -> LlmUsageRecord:
    usage = payload.get("usage")
    raw = usage if isinstance(usage, dict) else {}

    if provider == "anthropic":
        input_tokens = _non_negative_int(raw.get("input_tokens"))
        output_tokens = _non_negative_int(raw.get("output_tokens"))
        cached = sum(
            value or 0
            for value in (
                _non_negative_int(raw.get("cache_read_input_tokens")),
                _non_negative_int(raw.get("cache_creation_input_tokens")),
            )
        )
        cached_input_tokens = cached or None
        reasoning_tokens = None
    else:
        input_tokens = _non_negative_int(raw.get("prompt_tokens"))
        output_tokens = _non_negative_int(raw.get("completion_tokens"))
        prompt_details = raw.get("prompt_tokens_details")
        completion_details = raw.get("completion_tokens_details")
        cached_input_tokens = _non_negative_int(
            prompt_details.get("cached_tokens") if isinstance(prompt_details, dict) else None
        )
        reasoning_tokens = _non_negative_int(
            completion_details.get("reasoning_tokens")
            if isinstance(completion_details, dict)
            else None
        )

    total_tokens = _non_negative_int(raw.get("total_tokens"))
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens

    provider_cost = _non_negative_float(raw.get("cost"))
    if provider_cost is not None:
        cost_usd = provider_cost
        cost_source = "provider"
    else:
        input_rate = _non_negative_float(config.get("llm_input_cost_per_million"))
        output_rate = _non_negative_float(config.get("llm_output_cost_per_million"))
        if (
            input_tokens is not None
            and output_tokens is not None
            and (input_rate is not None or output_rate is not None)
        ):
            cost_usd = (
                input_tokens * (input_rate or 0.0) + output_tokens * (output_rate or 0.0)
            ) / 1_000_000
            cost_source = "configured"
        else:
            cost_usd = None
            cost_source = "unavailable"

    return LlmUsageRecord(
        provider=provider,
        model=model,
        status="success",
        latency_ms=round(latency_ms, 2),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_input_tokens,
        reasoning_tokens=reasoning_tokens,
        total_tokens=total_tokens,
        cost_usd=cost_usd,
        cost_source=cost_source,
    )


def _call_llm_api(source: str, config: dict[str, object] | None = None) -> LlmCallResult | None:
    cfg = config or {}
    provider = resolve_provider(cfg)
    model = resolve_model(cfg)
    guard = provider_breaker(provider)

    try:
        destination = resolve_destination(cfg)
    except LlmDestinationDenied as exc:
        logger.warning("Refused to call LLM provider %s: %s", provider, exc)
        guard.release_trial()
        return LlmCallResult(
            text=None,
            usage=LlmUsageRecord(
                provider=provider,
                model=model,
                status="rejected",
                latency_ms=0.0,
                error_code="destination_denied",
            ),
        )
    if destination is None:
        return None

    api_key = destination.api_key
    url = destination.url
    started = perf_counter()

    try:
        if provider == "anthropic":
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
            body = {
                "model": model,
                "max_tokens": settings.llm_max_tokens,
                "system": SYSTEM_PROMPT,
                "messages": [{"role": "user", "content": source}],
            }
            with httpx.Client(
                timeout=settings.llm_timeout_seconds, follow_redirects=False
            ) as client:
                res = client.post(url, headers=headers, json=body)
                res.raise_for_status()
                data = res.json()
                content = data.get("content", [])
                text = "".join(
                    b.get("text", "") for b in content if b.get("type") == "text"
                ).strip()
                guard.record_success()
                return LlmCallResult(
                    text=text or None,
                    usage=_usage_record(
                        provider=provider,
                        model=model,
                        payload=data,
                        latency_ms=(perf_counter() - started) * 1000,
                        config=cfg,
                    ),
                )

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if provider == "openrouter":
            origins = settings.cors_origins
            headers["HTTP-Referer"] = origins[0] if origins else "http://localhost:3000"
            headers["X-Title"] = settings.app_name

        body = {
            "model": model,
            "max_tokens": settings.llm_max_tokens,
            "temperature": settings.llm_temperature,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": source},
            ],
        }
        with httpx.Client(timeout=settings.llm_timeout_seconds, follow_redirects=False) as client:
            res = client.post(url, headers=headers, json=body)
            res.raise_for_status()
            data = res.json()
            choices = data.get("choices", [])
            if choices:
                text = str(choices[0].get("message", {}).get("content", "")).strip()
                guard.record_success()
                return LlmCallResult(
                    text=text or None,
                    usage=_usage_record(
                        provider=provider,
                        model=model,
                        payload=data,
                        latency_ms=(perf_counter() - started) * 1000,
                        config=cfg,
                    ),
                )

    except Exception as exc:
        logger.warning("LLM API call failed for provider %s: %s", provider, exc)
        status_code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        if is_transport_failure(exc):
            guard.record_failure()
        else:
            guard.record_success()
        return LlmCallResult(
            text=None,
            usage=LlmUsageRecord(
                provider=provider,
                model=model,
                status="error",
                latency_ms=round((perf_counter() - started) * 1000, 2),
                error_code=str(status_code) if status_code is not None else type(exc).__name__,
            ),
        )

    guard.record_success()
    return LlmCallResult(
        text=None,
        usage=LlmUsageRecord(
            provider=provider,
            model=model,
            status="rejected",
            latency_ms=round((perf_counter() - started) * 1000, 2),
            error_code="empty_response",
        ),
    )


def _apply_rewrite(
    insight: GeneratedInsight, config: dict[str, object] | None
) -> LlmUsageRecord | None:
    source = f"{insight.title}\n{insight.explanation}\n{insight.suggested_action}"

    guard = provider_breaker(resolve_provider(config))
    if not guard.allows():
        return LlmUsageRecord(
            provider=resolve_provider(config),
            model=resolve_model(config),
            status="error",
            latency_ms=0.0,
            error_code="circuit_open",
            insight_type=insight.type.value,
        )

    result = _call_llm_api(source, config=config)
    if result is None:
        guard.release_trial()
        return None

    usage = result.usage
    usage.insight_type = insight.type.value

    text = result.text
    if not text:
        if usage.status == "success":
            usage.status = "rejected"
            usage.error_code = "empty_response"
        return usage

    lines = [line.strip() for line in strip_emojis(text).splitlines() if line.strip()]
    if len(lines) < 3:
        usage.status = "rejected"
        usage.error_code = "invalid_format"
        return usage

    title, explanation, action = lines[0], lines[1], " ".join(lines[2:])

    if not _numbers_preserved(source, f"{title}\n{explanation}\n{action}"):
        logger.warning(
            "LLM rewrite for %s introduced a number not present in the computed insight; discarding.",
            insight.type,
        )
        usage.status = "rejected"
        usage.error_code = "number_validation"
        return usage

    insight.title = strip_emojis(title[:160])
    insight.explanation = strip_emojis(explanation)
    insight.suggested_action = strip_emojis(action)
    usage.applied = True
    return usage


def rewrite_insights(
    insights: list[GeneratedInsight],
    llm_config: dict[str, object] | None = None,
    usage_sink: list[LlmUsageRecord] | None = None,
) -> list[GeneratedInsight]:
    for insight in insights:
        insight.title = strip_emojis(insight.title)
        insight.explanation = strip_emojis(insight.explanation)
        insight.suggested_action = strip_emojis(insight.suggested_action)

    if not llm_enabled(llm_config) or not insights:
        return insights

    workers = min(settings.llm_max_concurrent_rewrites, len(insights))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="llm-rewrite") as pool:
        records = list(pool.map(lambda item: _apply_rewrite(item, llm_config), insights))

    if usage_sink is not None:
        usage_sink.extend(record for record in records if record is not None)

    return insights


def llm_enabled(llm_config: dict[str, object] | None = None) -> bool:
    if llm_config and llm_config.get("llm_api_key"):
        return True
    return bool(_deployment_key())


@dataclass(slots=True)
class LlmProbe:
    ok: bool
    provider: str
    model: str
    latency_ms: float
    error_code: str | None = None
    message: str = ""


PROBE_PROMPT = "Sales rose 4.0%\nRevenue for the quarter grew 4.0% over the prior quarter.\nHold the current plan."

PROBE_MESSAGES = {
    "401": "The provider rejected the API key.",
    "403": "The key is valid but not allowed to use this model.",
    "404": "The provider does not recognise that model name.",
    "429": "The provider is rate-limiting this key right now.",
    "destination_denied": "That provider address is not approved on this deployment.",
}


def probe(llm_config: dict[str, object] | None = None) -> LlmProbe:
    provider = resolve_provider(llm_config)
    model = resolve_model(llm_config)

    if not llm_enabled(llm_config):
        return LlmProbe(
            ok=False,
            provider=provider,
            model=model,
            latency_ms=0.0,
            error_code="no_key",
            message="No API key is configured for this provider.",
        )

    result = _call_llm_api(PROBE_PROMPT, config=llm_config)
    if result is None:
        return LlmProbe(
            ok=False,
            provider=provider,
            model=model,
            latency_ms=0.0,
            error_code="no_key",
            message="No API key is configured for this provider.",
        )

    usage = result.usage
    if usage.status == "success" and result.text:
        return LlmProbe(
            ok=True,
            provider=usage.provider,
            model=usage.model,
            latency_ms=usage.latency_ms,
            message=f"{usage.model} answered in {usage.latency_ms / 1000:.1f}s.",
        )

    code = usage.error_code or "unknown"
    return LlmProbe(
        ok=False,
        provider=usage.provider,
        model=usage.model,
        latency_ms=usage.latency_ms,
        error_code=code,
        message=PROBE_MESSAGES.get(code, f"The provider could not be reached ({code})."),
    )
