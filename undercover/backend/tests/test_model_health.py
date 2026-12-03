import asyncio
from pathlib import Path

import httpx
import pytest

from undercover.agent.assessment import Proposal
from undercover.agent.routing import Candidate, Routing
from undercover.agent.service import Coordinator
from undercover.backend.main import create_app
from undercover.backend.records import connect


async def eventually(predicate):
    for _ in range(200):
        if await predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Condition did not become true")


def test_claims_wait_for_recovery_and_resume_same_thread(tmp_path: Path):
    now = [1000.0]
    probe_available = [False]
    calls = []

    async def ping(_model):
        if not probe_available[0]:
            raise TimeoutError

    async def assess(_model, claim, *_):
        calls.append(claim["claim_id"])
        if len(calls) == 1:
            raise TimeoutError
        return Proposal(
            outcome="refer",
            section="11. How to claim",
            reason="A receipt is missing. Request it.",
        )

    cfg = Routing(
        models=[Candidate(model="test", rpm=100)],
        provider_rpm={"openrouter": 100},
        workers=1,
    )
    coordinator = Coordinator(cfg, assess, ping)
    coordinator.health.clock = lambda: now[0]
    path = tmp_path / "pilot.db"
    app = create_app(path, coordinator=coordinator)

    async def check():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as api,
        ):
            with connect(path) as db:
                db.execute("UPDATE claims SET status='decided' WHERE id > 'CLM-1002'")
            assert (await api.post("/api/queue/process")).status_code == 202

            async def quarantined():
                return (await api.get("/api/model-health")).json()[0][
                    "state"
                ] == "unhealthy"

            await eventually(quarantined)
            claim = (await api.get("/api/claims/CLM-1001")).json()
            assert claim["status"] == "waiting"
            thread = claim["thread_id"]
            assert calls == []
            probe_available[0] = True
            now[0] = 1300
            coordinator.health.schedule_due()

            async def assessment_failed():
                return bool(calls) and await quarantined()

            await eventually(assessment_failed)
            assert calls == ["CLM-1001"]
            await asyncio.sleep(0.02)
            assert calls == ["CLM-1001"]
            assert (await api.get("/api/claims/CLM-1002")).json()["status"] == "waiting"
            now[0] = 1600
            coordinator.health.schedule_due()

            async def finished():
                return (await api.get("/api/claims/CLM-1002")).json()[
                    "status"
                ] == "decided"

            await eventually(finished)
            assert calls == ["CLM-1001", "CLM-1001", "CLM-1002"]
            assert (await api.get("/api/claims/CLM-1001")).json()["thread_id"] == thread
            assert (await api.get("/api/model-health")).json()[0]["state"] == "healthy"

    asyncio.run(check())


def test_persisted_failure_keeps_retry_time_after_backend_restart(tmp_path: Path):
    cfg = Routing(
        models=[Candidate(model="test", rpm=100)], provider_rpm={"openrouter": 100}
    )
    path = tmp_path / "pilot.db"
    coordinator = Coordinator(cfg)
    app = create_app(path, coordinator=coordinator)

    async def check():
        async with app.router.lifespan_context(app):
            coordinator.health.fail(cfg.models[0], TimeoutError())
            retry = coordinator.health.entries["openrouter/test"].retry_at
        replacement = Coordinator(cfg)
        second = create_app(path, coordinator=replacement)
        async with second.router.lifespan_context(second):
            assert replacement.health.entries["openrouter/test"].retry_at == retry
            assert replacement.health.entries["openrouter/test"].state == "unhealthy"

    asyncio.run(check())


@pytest.mark.parametrize("persistent_failure", [False, True])
def test_batch_retries_deadline_with_healthy_models(
    tmp_path: Path, monkeypatch, persistent_failure
):
    cfg = Routing(
        models=[Candidate(model="test", rpm=100)],
        provider_rpm={"openrouter": 100},
        workers=1,
    )
    coordinator = Coordinator(cfg)
    calls = []

    async def select(evidence, *_):
        calls.append(evidence["claim_id"])
        if len(calls) == 1 or persistent_failure:
            raise TimeoutError
        return "refer", {"reason": "Missing receipt.", "section": "11. How to claim"}

    monkeypatch.setattr(coordinator, "select", select)
    path = tmp_path / "pilot.db"
    app = create_app(path, coordinator=coordinator)

    async def check():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as api,
        ):
            with connect(path) as db:
                db.execute("UPDATE claims SET status='decided' WHERE id > 'CLM-1002'")
            await api.post("/api/queue/process")
            thread = (await api.get("/api/claims/CLM-1001")).json()["thread_id"]

            async def finished():
                if persistent_failure:
                    events = (await api.get("/api/claims/CLM-1001/events")).json()
                    return sum(e["kind"] == "failed" for e in events) == 2
                return (await api.get("/api/claims/CLM-1002")).json()[
                    "status"
                ] == "decided"

            await eventually(finished)
            await asyncio.sleep(0.05)
            expected = ["CLM-1001", "CLM-1001"]
            if not persistent_failure:
                expected.append("CLM-1002")
            assert calls == expected
            assert (await api.get("/api/claims/CLM-1001")).json()["thread_id"] == thread

    asyncio.run(check())
