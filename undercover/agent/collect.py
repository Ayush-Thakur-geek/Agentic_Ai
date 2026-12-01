"""Collect isolated assessments from the claims API without writing claim state."""

import argparse
import asyncio
import json
from pathlib import Path
from time import monotonic

import httpx
from openai import APIError, RateLimitError

from .assessment import assess, operation
from .routing import Capacity
from .service import configuration


async def collect(
    api: httpx.AsyncClient, capacity: Capacity, claim_ids, models, assessor=assess
):
    instructions = (await api.get("/api/instructions")).raise_for_status().json()
    wording = (await api.get("/api/wording")).raise_for_status().json()["text"]
    attempts = []

    async def evaluate(m, evidence):
        rate_limits = 0
        result = None
        needs_review = False
        async with capacity.acquire(m):
            start = monotonic()
            try:
                async with asyncio.timeout(capacity.config.deadline_seconds):
                    proposal = await assessor(
                        m, evidence, instructions["text"], wording
                    )
                outcome, body = operation(proposal, evidence, wording)
                result = {
                    "outcome": outcome,
                    "amount_cents": body.get("amount_cents", 0),
                    "section": body["section"],
                }
                needs_review = (
                    proposal.conflicting_evidence or proposal.competing_clauses
                )
            except RateLimitError as exc:
                rate_limits = 1
                retry = exc.response.headers.get("retry-after", "60")
                capacity.throttle(m, float(retry) if retry.isdecimal() else 60)
            except (ValueError, TimeoutError, httpx.HTTPError, APIError):
                pass
        return {
            "claim_id": evidence["claim_id"],
            "model": capacity.key(m),
            "result": result,
            "needs_review": needs_review,
            "seconds": monotonic() - start,
            "requests": 1,
            "valid_calls": 0,
            "rate_limits": rate_limits,
            "tool_calls": 0,
        }

    for cid in claim_ids:
        detail = (await api.get("/api/claims/" + cid)).raise_for_status().json()
        evidence = {
            k: v
            for k, v in detail.items()
            if k not in {"decision", "signature", "receipt", "thread_id", "status"}
        }
        attempts.extend(await asyncio.gather(*(evaluate(m, evidence) for m in models)))
    return {"instruction_version": instructions["version"], "attempts": attempts}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--claims", nargs="+", required=True)
    parser.add_argument("--models", nargs="+", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    capacity = Capacity(configuration())
    candidates = {capacity.key(m): m for m in capacity.config.models}
    async with httpx.AsyncClient(base_url=args.api) as api:
        result = await collect(
            api, capacity, args.claims, [candidates[m] for m in args.models]
        )
    with args.output.open("x") as file:
        json.dump(result, file, indent=2)


if __name__ == "__main__":
    asyncio.run(main())
