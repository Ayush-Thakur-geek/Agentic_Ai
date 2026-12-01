"""Reassess development misses and a control sample through a read-only collector."""

import argparse
import asyncio
import json
from pathlib import Path

import httpx

from undercover.agent.collect import collect
from undercover.agent.routing import Capacity
from undercover.agent.service import configuration

from .scoring import Attempt, Experiment, correct, score


def selection(experiment: Experiment, source: str):
    if experiment.split != "development":
        raise ValueError("Replay selection requires a development experiment")
    report = score(experiment)
    target = report["models"][0]["model"]
    if source == target:
        raise ValueError("Choose a lower-ranked source model")
    references = {c.claim_id: c.reference for c in experiment.cases}
    source_rows = [r for r in experiment.attempts if r.model == source]
    if not source_rows:
        raise ValueError("Unknown source model")
    misses = [
        r.claim_id for r in source_rows if not correct(r.result, references[r.claim_id])
    ]
    controls = [r.claim_id for r in source_rows if r.claim_id not in misses][
        : max(1, len(misses))
    ]
    return target, misses, controls


async def replay(experiment, source, api, capacity, collector=collect):
    target, misses, controls = selection(experiment, source)
    candidate = next(
        (m for m in capacity.config.models if capacity.key(m) == target), None
    )
    if candidate is None:
        raise ValueError("Winning model is unavailable in the current configuration")
    batch = await collector(api, capacity, sorted(misses + controls), [candidate])
    if batch["instruction_version"] != experiment.instruction_version:
        raise ValueError("Replay instructions differ from the original run")
    rows = {r.claim_id: r for r in map(Attempt.model_validate, batch["attempts"])}
    refs = {c.claim_id: c.reference for c in experiment.cases}
    return {
        "run": experiment.run,
        "source": source,
        "target": target,
        "attempts": batch["attempts"],
        "misses_replayed": len(misses),
        "correct_rechecked": len(controls),
        "recovered": sum(correct(rows[i].result, refs[i]) for i in misses),
        "errors_introduced": sum(
            not correct(rows[i].result, refs[i]) for i in controls
        ),
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    experiment = Experiment.model_validate_json(args.experiment.read_text())
    async with httpx.AsyncClient(base_url=args.api) as api:
        batch = await replay(experiment, args.source, api, Capacity(configuration()))
    with args.output.open("x") as file:
        json.dump(batch, file, indent=2)


if __name__ == "__main__":
    asyncio.run(main())
