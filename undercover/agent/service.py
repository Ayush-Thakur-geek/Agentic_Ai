import asyncio
import hashlib
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from time import monotonic

import httpx
from dotenv import load_dotenv

from .assessment import Proposal, assess, operation
from .health import MODEL_ERRORS, RATE_STATUS, ModelHealth, Probe, error_details
from .routing import Candidate, Capacity, Routing

Assess = Callable[[Candidate, dict, str, str], Awaitable[Proposal]]


def configuration() -> Routing:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    raw = os.getenv("UNDERCOVER_ROUTING")
    if raw is None:
        raw = Path(__file__).with_name("models.json").read_text()
    return Routing.model_validate_json(raw)


class Coordinator:
    def __init__(
        self, config: Routing, assessor: Assess = assess, prober: Probe | None = None
    ):
        self.config = config
        self.capacity = Capacity(config)
        self.assessor = assessor
        self.health = ModelHealth(self.capacity, prober)
        self.rank: dict[str, int] = {}

    async def run(self, claim_id: str, thread_id: str, api: httpx.AsyncClient):
        url = "/api/claims/" + claim_id

        async def event(kind: str, details: dict):
            result = await api.post(
                url + "/events",
                json={"thread_id": thread_id, "kind": kind, "details": details},
            )
            result.raise_for_status()

        evidence = (await api.get(url)).raise_for_status().json()
        if evidence.pop("thread_id") != thread_id:
            raise ValueError("Thread does not own this claim")
        status = evidence.pop("status")
        decision = evidence.pop("decision")
        evidence.pop("receipt")
        evidence.pop("signature")
        if decision:
            if decision["outcome"] == "approve" and status == "in_progress":
                await self.pay(api, url, decision, event)
            return
        instructions = (await api.get("/api/instructions")).raise_for_status().json()
        wording = (await api.get("/api/wording")).raise_for_status().json()["text"]
        await event("read", {"message": "Read claim evidence and policy wording"})
        try:
            action = await self.select(evidence, instructions["text"], wording, event)
        except (TimeoutError, ValueError) as exc:
            await event("failed", {"message": str(exc) or "Model deadline expired"})
            return
        outcome, body = action
        result = (
            (await api.post(url + "/" + outcome, json=body)).raise_for_status().json()
        )
        await event("decision", {"outcome": outcome, "section": body["section"]})
        if outcome == "approve" and result["status"] == "in_progress":
            await self.pay(api, url, body, event)

    @staticmethod
    async def pay(api, url, decision, event):
        receipt = (
            (
                await api.post(
                    url + "/payment", json={"amount_cents": decision["amount_cents"]}
                )
            )
            .raise_for_status()
            .json()
        )
        await event("payment", receipt)

    async def attempt(self, m, context, event, route):
        if m not in self.health.healthy():
            return None
        evidence, instructions, wording = context
        started = monotonic()
        details = {"model": m.model, "provider": m.provider, "route": route}
        try:
            async with (
                self.capacity.acquire(m),
                asyncio.timeout(
                    min(
                        self.config.deadline_seconds,
                        self.config.request_timeout_seconds,
                    )
                ),
            ):
                if m not in self.health.healthy():
                    return None
                await event("assessment_started", details.copy())
                proposal = await self.assessor(m, evidence, instructions, wording)
            details["proposal"] = proposal.model_dump()
            result = operation(proposal, evidence, wording)
        except MODEL_ERRORS as exc:
            self.health.fail(m, exc)
            details["error"] = type(exc).__name__
            details["rate_limited"] = error_details(exc)[0] == RATE_STATUS
            details["availability"] = self.health.entries[self.capacity.key(m)].state
        else:
            await event(
                "assessment",
                {**details, "valid": True, "seconds": monotonic() - started},
            )
            return proposal, result
        await event(
            "assessment", {**details, "valid": False, "seconds": monotonic() - started}
        )
        return None

    async def available(self, models):
        """Reconsider all candidates while waiting for health or request capacity."""
        while True:
            eligible = [m for m in models if m in self.health.healthy()]
            ready = [m for m in eligible if self.capacity.delay(m) == 0]
            if ready:
                return ready[0]
            if not eligible and not self.health.tasks:
                raise ValueError("No healthy model can complete this claim")
            await asyncio.sleep(0.02)

    async def select(self, evidence, instructions, wording, event):
        await self.health.wait_ready()
        models = sorted(
            self.config.models,
            key=lambda m: (
                self.capacity.delay(m),
                self.rank.get(self.capacity.key(m), len(self.rank)),
            ),
        )

        async def call(m, route):
            return await self.attempt(
                m, (evidence, instructions, wording), event, route
            )

        async with asyncio.timeout(self.config.deadline_seconds):
            remaining = models.copy()
            while remaining:
                route = "initial" if len(remaining) == len(models) else "fallback"
                m = await self.available(remaining)
                remaining.remove(m)
                result = await call(m, route)
                if result:
                    break
            else:
                raise ValueError("No valid proposal before the deadline")
            proposal, action = result
            if proposal.conflicting_evidence or proposal.competing_clauses:
                return await self.review(self.health.healthy(), call, action)
            sample = self.config.shadow_every
            bucket = int.from_bytes(
                hashlib.sha256(evidence["claim_id"].encode()).digest()[:4]
            )
            if sample and len(models) > 1 and bucket % sample == 0:
                second = next(candidate for candidate in models if candidate != m)
                try:
                    async with asyncio.timeout(self.config.deadline_seconds / 4):
                        await call(second, "sample")
                except TimeoutError:
                    await event("sample", {"message": "Sample deadline expired"})
            return action

    async def review(self, models, call, first):
        section = first[1]["section"]
        reference = {
            "reason": "The evidence requires independent review. "
            "A handler must resolve the coverage or payment decision.",
            "section": section,
        }
        if len(models) <= 1:
            return "refer", reference
        ranked = sorted(
            models, key=lambda m: self.rank.get(self.capacity.key(m), len(self.rank))
        )
        try:
            async with asyncio.timeout(self.config.deadline_seconds / 2):
                pair = await asyncio.gather(*(call(m, "review") for m in ranked[:2]))
        except TimeoutError:
            return "refer", reference
        if not all(pair):
            return "refer", reference
        actions = [first, *(r[1] for r in pair if r)]
        if len({(o, b.get("amount_cents")) for o, b in actions}) != 1:
            return "refer", reference
        return actions[1]


async def run(claim_id: str, thread_id: str):
    """Process a claim on the configured backend API."""
    async with httpx.AsyncClient(
        base_url=os.getenv("UNDERCOVER_API_URL", "http://127.0.0.1:8000")
    ) as api:
        response = await api.post(f"/api/claims/{claim_id}/threads/{thread_id}/process")
        return response.raise_for_status().json()
