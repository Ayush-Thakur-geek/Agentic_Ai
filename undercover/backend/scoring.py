"""Score frozen, independent model assessments and compare routing policies."""

import argparse
import json
import math
import sqlite3
from collections import defaultdict, deque
from pathlib import Path
from statistics import mean, median
from typing import Literal

from pydantic import BaseModel, Field

Outcome = Literal["approve", "decline", "refer"]
SIGN_OFF_LIMIT_CENTS = 100_000


class Judgment(BaseModel):
    outcome: Outcome
    amount_cents: int = Field(ge=0)
    section: str | None = None


class Attempt(BaseModel):
    model: str
    claim_id: str
    result: Judgment | None
    seconds: float = Field(ge=0)
    requests: int = Field(ge=1)
    needs_review: bool
    valid_calls: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    rate_limits: int = Field(default=0, ge=0)


class Case(BaseModel):
    claim_id: str
    reference: Judgment
    requires_manual: bool = False
    corrected: bool | None = None
    manual_seconds: float | None = Field(default=None, ge=0)
    assisted_seconds: float | None = Field(default=None, ge=0)


class Experiment(BaseModel):
    run: str
    instruction_version: str
    shared_rpm: int = Field(default=10, gt=0)
    split: Literal["development", "held_out"]
    cases: list[Case] = Field(min_length=1)
    attempts: list[Attempt] = Field(min_length=1)


def correct(pred: Judgment | None, ref: Judgment) -> bool:
    return bool(
        pred
        and pred.outcome == ref.outcome
        and (ref.outcome != "approve" or pred.amount_cents == ref.amount_cents)
    )


def model_score(name: str, rows: dict[str, Attempt], cases: dict[str, Case]):
    pairs = [(r, cases[i].reference) for i, r in rows.items()]
    total = len(cases)
    joint = sum(correct(r.result, ref) for r, ref in pairs)
    approvals = [
        r.result.amount_cents == ref.amount_cents if r.result else False
        for r, ref in pairs
        if ref.outcome == "approve"
    ]
    citations = [
        r.result.section == ref.section if r.result else False
        for r, ref in pairs
        if ref.section
    ]
    times = sorted(r.seconds for r in rows.values())
    tool_calls = sum(r.tool_calls for r in rows.values())
    return {
        "model": name,
        "correct": joint,
        "attempted": total,
        "accuracy": joint / total,
        "decision_accuracy": sum(
            bool(r.result and r.result.outcome == ref.outcome) for r, ref in pairs
        )
        / total,
        "payout_accuracy": mean(approvals) if approvals else None,
        "citation_accuracy": mean(citations) if citations else None,
        "latency": median(times),
        "p95_seconds": times[math.ceil(0.95 * total) - 1],
        "failure_rate": sum(r.result is None for r in rows.values()) / total,
        "valid_tool_call_rate": sum(r.valid_calls for r in rows.values()) / tool_calls
        if tool_calls
        else None,
    }


def compare_replay(rows, better, cases):
    misses = [i for i, r in rows.items() if not correct(r.result, cases[i].reference)]
    hits = [i for i in rows if i not in misses]
    return {
        "misses_replayed": len(misses),
        "recovered": sum(correct(better[i].result, cases[i].reference) for i in misses),
        "correct_rechecked": len(hits),
        "errors_introduced": sum(
            not correct(better[i].result, cases[i].reference) for i in hits
        ),
    }


class ReplayClock:
    def __init__(self, rpm: int):
        self.rpm = rpm
        self.requests: deque[float] = deque()
        self.model_free: dict[str, float] = {}
        self.latest = 0.0

    def schedule(self, row: Attempt, earliest: float) -> float:
        start = max(earliest, self.model_free.get(row.model, 0), self.latest)
        for _ in range(row.requests):
            while self.requests and self.requests[0] <= start - 60:
                self.requests.popleft()
            if len(self.requests) >= self.rpm:
                start = max(start, self.requests.popleft() + 60)
            self.requests.append(start)
        self.latest = start
        self.model_free[row.model] = start + row.seconds
        return self.model_free[row.model]


def simulate(
    groups: dict[str, dict[str, Attempt]], cases: dict[str, Case], mode: str, rpm: int
):
    clock = ReplayClock(rpm)
    models = list(groups)
    completed = []
    calls = limits = matches = referrals = automatic = 0
    for index, (cid, case) in enumerate(cases.items()):
        name = models[0] if mode == "single" else models[index % len(models)]
        row = groups[name][cid]
        parallel = mode == "parallel"
        escalate = mode == "selective" and (row.needs_review or row.result is None)
        first_finish = clock.schedule(row, 0)
        rows = [row]
        finish = first_finish
        if (parallel or escalate) and len(models) > 1:
            other = next(model for model in models if model != name)
            second = groups[other][cid]
            finish = max(
                finish, clock.schedule(second, 0 if parallel else first_finish)
            )
            rows.append(second)
        completed.append(finish)
        calls += sum(r.requests for r in rows)
        limits += sum(r.rate_limits for r in rows)
        results = [r.result for r in rows if r.result]
        if not results:
            continue
        chosen = results[0]
        disagreement = any(
            (r.outcome, r.amount_cents) != (chosen.outcome, chosen.amount_cents)
            for r in results[1:]
        )
        if disagreement or (len(rows) > 1 and len(results) < len(rows)):
            chosen = chosen.model_copy(update={"outcome": "refer", "amount_cents": 0})
        referrals += int(chosen.outcome == "refer")
        automatic += int(
            chosen.outcome != "refer" and chosen.amount_cents <= SIGN_OFF_LIMIT_CENTS
        )
        matches += int(correct(chosen, case.reference))
    return {
        "mode": mode,
        "estimated_queue_seconds": max(completed),
        "p95_completion_seconds": sorted(completed)[
            math.ceil(0.95 * len(completed)) - 1
        ],
        "requests": calls,
        "requests_per_claim": calls / len(cases),
        "recorded_rate_limit_events": limits,
        "correct": matches,
        "referrals": referrals,
        "straight_through_share": automatic / len(cases),
    }


def score(experiment: Experiment):
    cases = {c.claim_id: c for c in experiment.cases}
    groups: dict[str, dict[str, Attempt]] = defaultdict(dict)
    for row in experiment.attempts:
        if row.claim_id in groups[row.model]:
            raise ValueError("Duplicate model assessment on a claim")
        groups[row.model][row.claim_id] = row
    if len(cases) != len(experiment.cases) or any(
        rows.keys() != cases.keys() for rows in groups.values()
    ):
        raise ValueError("Each model must attempt the same distinct claims")
    board = sorted(
        [model_score(name, rows, cases) for name, rows in groups.items()],
        key=lambda s: (-s["accuracy"], s["latency"], s["model"]),
    )
    best = board[0]["model"]
    replays = {
        name: compare_replay(rows, groups[best], cases)
        for name, rows in groups.items()
        if name != best
    }
    reviewed = [
        c
        for c in cases.values()
        if c.manual_seconds is not None and c.assisted_seconds is not None
    ]
    corrections = [c.corrected for c in cases.values() if c.corrected is not None]
    modes = [
        simulate(groups, cases, mode, experiment.shared_rpm)
        for mode in ("single", "distributed", "selective", "parallel")
    ]
    return {
        "run": experiment.run,
        "split": experiment.split,
        "instruction_version": experiment.instruction_version,
        "models": board,
        "accuracy_by_manual_requirement": {
            name: {
                label: {
                    "correct": sum(
                        correct(rows[c.claim_id].result, c.reference)
                        for c in cases.values()
                        if c.requires_manual == required
                    ),
                    "attempted": sum(
                        c.requires_manual == required for c in cases.values()
                    ),
                }
                for label, required in (("wording", False), ("manual", True))
            }
            for name, rows in groups.items()
        },
        "modes": modes,
        "handler_correction_rate": mean(corrections) if corrections else None,
        "replay_against": best,
        "replay": replays,
        "case_counts": {
            "total": len(cases),
            "manual": sum(c.requires_manual for c in cases.values()),
        },
        "observed_review_pairs": len(reviewed),
        "median_manual_seconds": median(float(c.manual_seconds or 0) for c in reviewed)
        if reviewed
        else None,
        "median_assisted_seconds": median(
            float(c.assisted_seconds or 0) for c in reviewed
        )
        if reviewed
        else None,
    }


def publish(report: dict, path: Path):
    if report["split"] != "development":
        raise ValueError("Only development results can set routing preferences")
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO leaderboard(report) VALUES (?)", (json.dumps(report),))


def measured_modes(experiment: Experiment, benchmark: dict):
    cases = {c.claim_id: c.reference for c in experiment.cases}
    if benchmark["instruction_version"] != experiment.instruction_version:
        raise ValueError("Benchmark instructions differ")
    reports = []
    for run in benchmark["runs"]:
        rows = run["claims"]
        if len(rows) != len(cases) or {r["claim_id"] for r in rows} != cases.keys():
            raise ValueError("Benchmark cases differ")
        results = []
        for row in rows:
            action = row["action"]
            pred = (
                Judgment(
                    outcome=action[0],
                    amount_cents=action[1].get("amount_cents", 0),
                    section=action[1]["section"],
                )
                if action
                else None
            )
            results.append(pred)
        times = sorted(row["completion_seconds"] for row in rows)
        reports.append(
            {
                "mode": run["mode"],
                "queue_seconds": run["queue_seconds"],
                "p95_seconds": times[math.ceil(0.95 * len(rows)) - 1],
                "requests_per_claim": run["requests"] / len(rows),
                "rate_limit_events": run["rate_limit_events"],
                "failures": sum(p is None for p in results),
                "referrals": sum(bool(p and p.outcome == "refer") for p in results),
                "correct": sum(
                    correct(p, cases[r["claim_id"]])
                    for p, r in zip(results, rows, strict=True)
                ),
                "attempted": len(rows),
            }
        )
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path, help="Frozen Experiment JSON")
    parser.add_argument(
        "--predictions", type=Path, help="Separate frozen collector output"
    )
    parser.add_argument("--publish-development", type=Path, metavar="PILOT_DB")
    parser.add_argument(
        "--benchmark", type=Path, help="Measured read-only benchmark output"
    )
    args = parser.parse_args()
    data = json.loads(args.experiment.read_text())
    if args.predictions:
        predictions = json.loads(args.predictions.read_text())
        if predictions["instruction_version"] != data["instruction_version"]:
            raise ValueError("Instruction versions differ")
        data["attempts"] = predictions["attempts"]
    experiment = Experiment.model_validate(data)
    report = score(experiment)
    if args.benchmark:
        report["measured_modes"] = measured_modes(
            experiment, json.loads(args.benchmark.read_text())
        )
    if args.publish_development:
        publish(report, args.publish_development)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
