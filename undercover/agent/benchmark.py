"""Measure four routing policies on identical evidence without committing decisions."""

import argparse
import asyncio
import json
from pathlib import Path
from time import monotonic

import httpx

from .assessment import assess
from .routing import Capacity
from .service import Coordinator, configuration


async def measure(contexts, coordinator, mode: str):
    await coordinator.health.wait_ready()
    semaphore = asyncio.Semaphore(coordinator.config.workers)
    start = monotonic()

    async def evaluate(cid, context):
        events = []

        async def event(kind, details):
            events.append({"kind": kind, **details})

        async with semaphore:
            try:
                async with asyncio.timeout(coordinator.config.deadline_seconds):
                    action = await choose(coordinator, context, event, mode)
            except (TimeoutError, ValueError):
                action = None
        return {
            "claim_id": cid,
            "action": action,
            "completion_seconds": monotonic() - start,
            "attempts": events,
        }

    rows = await asyncio.gather(
        *(evaluate(cid, context) for cid, context in contexts.items())
    )
    return {
        "mode": mode,
        "queue_seconds": monotonic() - start,
        "claims": rows,
        "requests": sum(
            e["kind"] == "assessment_started" for r in rows for e in r["attempts"]
        ),
        "rate_limit_events": sum(
            bool(e.get("rate_limited")) for r in rows for e in r["attempts"]
        ),
    }


async def choose(coordinator, context, event, mode):
    if mode == "selective":
        return await coordinator.select(*context, event)
    models = coordinator.health.healthy()
    if not models:
        raise ValueError("No models configured")
    if mode == "distributed":
        models = sorted(models, key=coordinator.capacity.delay)
    candidates = models[:2] if mode == "parallel" else models[:1]
    if len(candidates) == 1:
        proposals = [await coordinator.attempt(candidates[0], context, event, mode)]
    else:
        proposals = await asyncio.gather(
            *(coordinator.attempt(m, context, event, mode) for m in candidates)
        )

    valid = [p[1] for p in proposals if p]
    if not valid:
        raise ValueError("No valid proposal")
    if (
        len(valid) != len(candidates)
        or len({(o, b.get("amount_cents")) for o, b in valid}) > 1
    ):
        return "refer", {
            "section": valid[0][1]["section"],
            "reason": "Independent reviews disagree or are incomplete.",
        }
    return valid[0]


async def benchmark(api, config, ids, assessor=assess):
    text = (await api.get("/api/instructions")).raise_for_status().json()
    wording = (await api.get("/api/wording")).raise_for_status().json()["text"]
    contexts = {}
    for cid in ids:
        detail = (await api.get("/api/claims/" + cid)).raise_for_status().json()
        evidence = {
            k: v
            for k, v in detail.items()
            if k not in {"decision", "signature", "receipt", "thread_id", "status"}
        }
        contexts[cid] = (evidence, text["text"], wording)
    coordinator = Coordinator(config, assessor)
    runs = []
    for mode in ("single", "distributed", "selective", "parallel"):
        # Each measurement starts with the same available rolling-minute budget.
        if runs:
            await drain_window(coordinator.capacity)
        runs.append(await measure(contexts, coordinator, mode))
    await coordinator.health.close()
    return {"instruction_version": text["version"], "runs": runs}


async def drain_window(capacity: Capacity):
    latest = max(
        (window[-1] for window in capacity.windows.values() if window), default=0
    )
    await asyncio.sleep(max(0, latest + 60 - capacity.clock()))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--claims", required=True, nargs="+")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    async with httpx.AsyncClient(base_url=args.api) as api:
        result = await benchmark(api, configuration(), args.claims)
    with args.output.open("x") as file:
        json.dump(result, file, indent=2)


if __name__ == "__main__":
    asyncio.run(main())
