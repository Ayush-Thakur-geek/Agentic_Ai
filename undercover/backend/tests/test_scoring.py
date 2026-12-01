import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from undercover.agent import benchmark as bench
from undercover.agent.assessment import Proposal
from undercover.agent.collect import collect
from undercover.agent.routing import Candidate, Capacity, Routing
from undercover.backend.main import create_app
from undercover.backend.replay import replay
from undercover.backend.scoring import (
    Attempt,
    Case,
    Experiment,
    Judgment,
    measured_modes,
    publish,
    score,
)


def comparison():
    claims = [
        Case(claim_id=name, reference=Judgment(outcome="approve", amount_cents=100001))
        for name in ("one", "two", "three")
    ]
    attempts = []
    for name, amounts in (
        ("fast", (100001, 100000, 99999)),
        ("strong", (99999, 100001, 100001)),
    ):
        for c, amount in zip(claims, amounts, strict=True):
            attempts.append(
                Attempt(
                    claim_id=c.claim_id,
                    model=name,
                    result=Judgment(outcome="approve", amount_cents=amount),
                    seconds=2,
                    requests=1,
                    needs_review=True,
                    valid_calls=0,
                    tool_calls=0,
                )
            )
    return Experiment(
        run="synthetic",
        instruction_version="1",
        split="development",
        cases=claims,
        attempts=attempts,
    )


def test_common_cases_and_replay(tmp_path: Path) -> None:
    experiment = comparison()
    report = score(experiment)
    assert [r["model"] for r in report["models"]] == ["strong", "fast"]
    assert report["models"][0]["decision_accuracy"] == 1
    assert report["models"][0]["payout_accuracy"] == pytest.approx(2 / 3)
    assert report["replay"]["fast"] == {
        "misses_replayed": 2,
        "recovered": 2,
        "correct_rechecked": 1,
        "errors_introduced": 1,
    }
    assert report["modes"][0]["requests"] == 3
    assert report["modes"][-1]["requests"] == 6
    path = tmp_path / "test.db"
    with TestClient(create_app(path)) as client:
        publish(report, path)
        assert client.get("/api/model-leaderboard").json()["run"] == "synthetic"
        with pytest.raises(ValueError, match="development"):
            publish({**report, "split": "held_out"}, path)
    experiment.attempts.pop()
    with pytest.raises(ValueError, match="same distinct claims"):
        score(experiment)


def test_replay_receives_only_evidence(tmp_path: Path):
    app = create_app(tmp_path / "pilot.db")
    model = Candidate(model="test", rpm=10)
    captured = []

    async def assessor(_model, evidence, instructions, wording):
        captured.append(json.dumps(evidence))
        return Proposal(
            outcome="refer",
            reason="A receipt is missing. Request a receipt.",
            section="11. How to claim",
        )

    async def evaluate():
        config = Routing(models=[model], provider_rpm={"openrouter": 10})
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as api,
        ):
            report = await collect(
                api, Capacity(config), ["CLM-1001"], [model], assessor
            )
            assert report["attempts"][0]["result"]["outcome"] == "refer"
            assert (await api.get("/api/claims/CLM-1001")).json()["status"] == "waiting"
            assert "decision" not in captured[0]

    asyncio.run(evaluate())


def test_reprocesses_misses_with_only_ids_sent_to_collector():
    experiment = comparison()
    for row in experiment.attempts:
        row.model = "openrouter/" + row.model
    cap = Capacity(
        Routing(
            models=[Candidate(model="strong", rpm=5)], provider_rpm={"openrouter": 5}
        )
    )

    async def isolated(_api, _capacity, ids, models):
        assert ids == ["one", "three", "two"]
        assert [m.model for m in models] == ["strong"]
        return {
            "instruction_version": "1",
            "attempts": [
                r.model_dump()
                for r in experiment.attempts
                if r.model == "openrouter/strong"
            ],
        }

    result = asyncio.run(replay(experiment, "openrouter/fast", None, cap, isolated))
    assert result["recovered"] == 2
    assert result["errors_introduced"] == 1


def test_measures_all_four_policies(tmp_path: Path, monkeypatch):
    cfg = Routing(
        models=[Candidate(model=name, rpm=100) for name in ("a", "b")],
        provider_rpm={"openrouter": 100},
    )
    app = create_app(tmp_path / "test.db")

    async def instant_window(_capacity):
        pass

    monkeypatch.setattr(bench, "drain_window", instant_window)

    async def assessor(*_):
        await asyncio.sleep(0)
        return Proposal(
            outcome="refer",
            section="11. How to claim",
            reason="A document is missing. Request it.",
        )

    ids = ["CLM-1001", "CLM-1002"]

    async def check():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as api,
        ):
            data = await bench.benchmark(api, cfg, ids, assessor)
            assert (await api.get("/api/claims/CLM-1001")).json()["status"] == "waiting"
            return data

    data = asyncio.run(check())
    distributed = next(r for r in data["runs"] if r["mode"] == "distributed")
    assert {r["attempts"][0]["model"] for r in distributed["claims"]} == {"a", "b"}
    exp = comparison()
    exp.cases = [
        Case(claim_id=i, reference=Judgment(outcome="refer", amount_cents=0))
        for i in ids
    ]
    reports = measured_modes(exp, data)
    assert len(reports) == 4
    assert all(r["correct"] == 2 for r in reports)
    assert reports[-1]["requests_per_claim"] == 2
