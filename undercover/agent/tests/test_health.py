import asyncio
from datetime import UTC, datetime
from email.utils import format_datetime

import httpx
import httpx2
import pytest
from openai import APIStatusError

from undercover.agent.health import ModelHealth, classification, probe, retry_after
from undercover.agent.routing import Candidate, Capacity, Routing


def config():
    return Routing(
        models=[Candidate(model=name, rpm=100) for name in ("a", "b", "c")],
        provider_rpm={"openrouter": 100},
        probe_timeout_seconds=0.02,
    )


def status_error(status, body, headers=None):
    return APIStatusError(
        "Provider error",
        response=httpx2.Response(
            status,
            json=body,
            headers=headers or {},
            request=httpx2.Request("POST", "https://provider.test"),
        ),
        body=body,
    )


@pytest.mark.parametrize(
    ("code", "body", "expected", "shared"),
    [
        (402, {}, "limit_exceeded", True),
        (429, {}, "unhealthy", True),
        (429, {"code": "insufficient_quota"}, "limit_exceeded", True),
        (
            403,
            {"metadata": {"limit_source": "openrouter_key_limit"}},
            "limit_exceeded",
            True,
        ),
        (
            402,
            {"metadata": {"limit_source": "openrouter_in_flight_budget"}},
            "unhealthy",
            False,
        ),
        (
            429,
            {"error": {"metadata": {"provider_name": "host", "provider_code": 429}}},
            "unhealthy",
            False,
        ),
        (503, {}, "unhealthy", False),
        (401, {}, "unhealthy", False),
    ],
)
def test_provider_error_categories(code, body, expected, shared):
    result = classification(status_error(code, body))
    assert result[:2] == (expected, shared)


def test_first_healthy_response_releases_work_and_recovery_waits_five_minutes():
    async def check():
        now = [1000.0]
        calls = []
        release_slow = asyncio.Event()

        async def ping(model):
            calls.append(model.model)
            if model.model == "b":
                await release_slow.wait()
            if model.model == "c":
                raise ValueError("Invalid response")

        health = ModelHealth(Capacity(config()), ping, lambda: now[0])
        await asyncio.wait_for(health.wait_ready(), 0.5)
        assert health.healthy()[0].model == "a"
        await asyncio.sleep(0.04)
        assert health.entries["openrouter/b"].state == "unhealthy"
        assert health.entries["openrouter/c"].retry_at == 1300
        await health.close()
        release_slow.set()
        now[0] = 1299
        health.schedule_due()
        assert not health.tasks
        now[0] = 1300
        health.schedule_due()
        await asyncio.gather(*list(health.tasks.values()))
        assert {m.model for m in health.healthy()} == {"a", "b"}
        assert calls.count("a") == 1
        assert calls.count("b") == 2
        await health.close()

    asyncio.run(check())


def test_shared_credit_limit_survives_restart_and_late_success():
    async def check():
        now = [1000.0]
        started = asyncio.Event()
        release = asyncio.Event()

        async def ping(_model):
            started.set()
            await release.wait()

        health = ModelHealth(Capacity(config()), ping, lambda: now[0])
        health.schedule_due()
        await started.wait()
        health.fail(config().models[0], status_error(402, {}))
        release.set()
        await asyncio.gather(*list(health.tasks.values()))
        assert not health.healthy()
        assert {e.retry_at for e in health.entries.values()} == {19000}
        restored = ModelHealth(Capacity(config()), ping, lambda: now[0])
        restored.restore(health.snapshot())
        restored.schedule_due()
        assert not restored.tasks
        now[0] = 19000
        restored.schedule_due()
        await asyncio.gather(*list(restored.tasks.values()))
        assert len(restored.healthy()) == 3
        await restored.close()
        await health.close()

    asyncio.run(check())


def test_probe_and_claim_share_the_request_budget():
    async def check():
        cfg = config()
        cfg.provider_rpm["openrouter"] = 1
        calls = []

        async def ping(m):
            calls.append(m.model)

        health = ModelHealth(Capacity(cfg), ping)
        await health.wait_ready()
        assert len(calls) == 1
        assert health.capacity.delay(cfg.models[0]) > 0
        assert health.capacity.delay(cfg.models[1]) > 0
        await health.close()

    asyncio.run(check())


def test_retry_after_date_and_seconds():
    assert retry_after({"retry-after": "18100"}, 1000) == 18100
    date = format_datetime(datetime.fromtimestamp(2000, UTC), usegmt=True)
    assert retry_after({"retry-after": date}, 1000) == 1000
    assert retry_after({"retry-after": "bad"}, 1000) == 0


@pytest.mark.parametrize("provider", ["openrouter", "nvidia"])
@pytest.mark.parametrize("content", ["OK", ""])
def test_probe_uses_provider_endpoint_without_claim_data(
    monkeypatch, provider, content
):
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": content}}]}
        )

    client = httpx.AsyncClient
    monkeypatch.setenv(provider.upper() + "_API_KEY", "test-key")
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(**kwargs, transport=httpx.MockTransport(respond)),
    )
    model = Candidate(model="test-model", provider=provider, rpm=5)
    if content:
        asyncio.run(probe(model))
    else:
        with pytest.raises(ValueError, match="no text"):
            asyncio.run(probe(model))
    assert (
        requests[0].url.path == "/api/v1/chat/completions"
        if provider == "openrouter"
        else requests[0].url.path == "/v1/chat/completions"
    )
    assert b"test-model" in requests[0].content
    assert b"Output exactly OK" in requests[0].content
    assert b'"max_tokens":128' in requests[0].content
    assert requests[0].headers["authorization"] == "Bearer test-key"


@pytest.mark.parametrize("field", ["reasoning", "reasoning_content"])
@pytest.mark.parametrize("finish", ["length", "stop"])
def test_reasoning_only_probe_requires_token_truncation(monkeypatch, field, finish):
    def respond(_request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            field: "Working through the prompt",
                        },
                        "finish_reason": finish,
                    }
                ]
            },
        )

    client = httpx.AsyncClient
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(**kwargs, transport=httpx.MockTransport(respond)),
    )
    if finish == "length":
        asyncio.run(probe(Candidate(model="reasoner", rpm=5)))
    else:
        with pytest.raises(ValueError, match="no text"):
            asyncio.run(probe(Candidate(model="reasoner", rpm=5)))


def test_new_batch_rechecks_healthy_models_and_respects_credit_cooldown():
    async def check():
        calls = []

        async def ping(model):
            calls.append(model.model)

        cfg = config()
        health = ModelHealth(Capacity(cfg), ping)
        await health.wait_ready()
        await asyncio.gather(*list(health.tasks.values()))
        health.fail(cfg.models[1], ValueError())
        retry = health.entries["openrouter/b"].retry_at
        health.prepare_batch()
        await health.wait_ready()
        assert calls.count("b") == 1
        assert health.entries["openrouter/b"].retry_at == retry
        assert calls.count("a") == 2
        await health.close()

    asyncio.run(check())


def test_explicit_daily_limit_and_failed_credit_recheck():
    error = status_error(429, {"message": "Rate limit exceeded: free-models-per-day."})
    assert classification(error)[:2] == ("limit_exceeded", True)
    now = [1000.0]
    health = ModelHealth(Capacity(config()), clock=lambda: now[0])
    health.fail(config().models[0], error)
    now[0] = 19000
    health.fail(config().models[0], TimeoutError())
    assert health.entries["openrouter/a"].state == "limit_exceeded"
    assert health.entries["openrouter/a"].retry_at == 37000
