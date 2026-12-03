import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from undercover.agent.assessment import Expense, Proposal, cents
from undercover.agent.routing import Candidate, Routing
from undercover.agent.service import Coordinator
from undercover.backend.main import create_app

directory = TemporaryDirectory()
seen: set[str] = set()


async def fixture_model(_model, claim, _instructions, _wording):
    await asyncio.sleep(1)
    claim_id = claim["claim_id"]
    if claim_id == "CLM-1004" and claim_id not in seen:
        seen.add(claim_id)
        raise ValueError("Simulated provider failure")
    if claim_id == "CLM-1003":
        return Proposal(
            outcome="approve",
            section="7. Emergency Medical",
            reason="The record confirms treatment. The eligible bill is covered.",
            expenses=[
                Expense(
                    item_index=0,
                    eligible_cents=100001 + cents(claim["plan"]["deductible"]),
                )
            ],
        )
    if claim_id == "CLM-1002":
        return Proposal(
            outcome="decline",
            section="5. Baggage and Personal Effects",
            reason="The policy exclusion applies. The loss falls outside cover.",
        )
    return Proposal(
        outcome="refer",
        section="11. How to claim",
        reason="A supporting document is missing. A handler should request it.",
    )


async def fixture_probe(_model):
    pass


config = Routing(
    models=[Candidate(model="browser-fixture", rpm=100)],
    provider_rpm={"openrouter": 100},
    unhealthy_retry_seconds=0.05,
)
app = create_app(
    Path(directory.name) / "test.db",
    coordinator=Coordinator(config, fixture_model, fixture_probe),
)
