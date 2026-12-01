import json
import os
from decimal import Decimal
from typing import Literal

from langchain.agents import create_agent
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .routing import Candidate


class Expense(BaseModel):
    item_index: int = Field(ge=0)
    eligible_cents: int = Field(ge=0)
    electronics: bool = False


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["approve", "decline", "refer"]
    reason: str = Field(min_length=1)
    section: str
    expenses: list[Expense] = Field(default_factory=list)
    third_party_cents: int = Field(default=0, ge=0)
    conflicting_evidence: bool = False
    competing_clauses: bool = False


def cents(amount: object) -> int:
    return int(Decimal(str(amount)) * 100)


def operation(proposal: Proposal, evidence: dict, wording: str):
    citation = proposal.section.removeprefix("## ").strip().casefold()
    matches = [
        line[3:]
        for line in wording.splitlines()
        if line.startswith("## ")
        and citation in {line[3:].casefold(), line[3:].partition(". ")[2].casefold()}
    ]
    if not citation or len(matches) != 1:
        raise ValueError("Unsupported citation")
    body = {"reason": proposal.reason, "section": matches[0]}
    if proposal.outcome != "approve":
        return proposal.outcome, body
    plan = evidence["plan"]
    benefit = evidence["claim_type"]
    cap = cents(
        plan[
            ("trip_cancellation" if benefit == "trip_interruption" else benefit)
            + "_max"
        ]
    )
    if benefit in {"trip_cancellation", "trip_interruption"}:
        cap = min(cap, cents(evidence["policy"]["trip"]["trip_cost"]))
    indices = [item.item_index for item in proposal.expenses]
    if len(set(indices)) != len(indices) or not indices:
        raise ValueError("Select distinct eligible claim items")
    eligible = sum(allowed(item, evidence) for item in proposal.expenses)
    deductible = (
        cents(plan["deductible"]) if benefit in {"baggage", "emergency_medical"} else 0
    )
    amount = min(cap, eligible - proposal.third_party_cents - deductible)
    if amount <= 0:
        raise ValueError("Approval needs a positive payable amount")
    calculation = (
        f"Eligible {eligible} cents less recoveries {proposal.third_party_cents} "
        f"and deductible {deductible}, capped at {cap} = {amount} cents."
    )
    return "approve", {**body, "amount_cents": amount, "calculation": calculation}


def allowed(item: Expense, evidence: dict) -> int:
    if item.item_index >= len(evidence["items"]):
        raise ValueError("Unknown expense")
    if item.eligible_cents > cents(evidence["items"][item.item_index]["amount"]):
        raise ValueError("Eligible expense exceeds claim item")
    if evidence["claim_type"] != "baggage":
        return item.eligible_cents
    limit = evidence["plan"]["per_item_limit"]
    if item.electronics and "electronics_plus" in evidence["policy"]["add_ons"]:
        limit = next(
            a["electronics_per_item_limit"]
            for a in evidence["add_ons"]
            if a["add_on"] == "electronics_plus"
        )
    return min(item.eligible_cents, cents(limit))


async def assess(
    m: Candidate, evidence: dict, instructions: str, wording: str
) -> Proposal:
    key = os.environ[m.provider.upper() + "_API_KEY"]
    base = {
        "openrouter": "https://openrouter.ai/api/v1",
        "nvidia": "https://integrate.api.nvidia.com/v1",
    }
    model = ChatOpenAI(
        model=m.model, base_url=base[m.provider], api_key=SecretStr(key), max_retries=0
    )
    prompt = (
        instructions
        + "\n"
        + wording
        + "\nReturn a single JSON object using this schema. "
        "Use zero-based item indexes. Flag conflicting evidence and competing clauses. "
        "Copy the cited section heading without its Markdown prefix.\n"
        + json.dumps(Proposal.model_json_schema())
    )
    agent = create_agent(model, system_prompt=prompt)
    output = await agent.ainvoke(
        {"messages": [{"role": "user", "content": json.dumps(evidence)}]}
    )
    response = output["messages"][-1].text.strip()
    lines = response.splitlines()
    if lines and lines[0].lower() in {"```json", "```"} and lines[-1] == "```":
        response = "\n".join(lines[1:-1])
    return Proposal.model_validate_json(response)
