import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .records import claim_row, connect, setting


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Reason(Request):
    reason: str = Field(min_length=1)
    section: str = Field(min_length=1)


class Approval(Reason):
    amount_cents: int = Field(gt=0, strict=True)
    calculation: str = Field(min_length=1)


class Payment(Request):
    amount_cents: int = Field(gt=0, strict=True)


class Signature(Request):
    handler_id: str


def setup(db: sqlite3.Connection) -> None:
    db.executescript("""
        CREATE TABLE IF NOT EXISTS runs (
            claim_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL UNIQUE);
        CREATE TABLE IF NOT EXISTS decisions (
            claim_id TEXT PRIMARY KEY, details TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS signatures (
            claim_id TEXT PRIMARY KEY, handler_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS payments (
            claim_id TEXT PRIMARY KEY, receipt_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL);
    """)


def state(db: sqlite3.Connection, cid: str):
    decision = db.execute(
        "SELECT details FROM decisions WHERE claim_id=?", (cid,)
    ).fetchone()
    run = db.execute("SELECT thread_id FROM runs WHERE claim_id=?", (cid,)).fetchone()
    receipt = db.execute("SELECT * FROM payments WHERE claim_id=?", (cid,)).fetchone()
    signature = db.execute(
        "SELECT * FROM signatures WHERE claim_id=?", (cid,)
    ).fetchone()
    return {
        "decision": json.loads(decision[0]) if decision else None,
        "thread_id": run[0] if run else None,
        "receipt": dict(receipt) if receipt else None,
        "signature": dict(signature) if signature else None,
    }


@contextmanager
def transaction(path: Path, cid: str) -> Iterator[sqlite3.Connection]:
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        claim_row(db, cid)
        yield db


def change_status(db: sqlite3.Connection, cid: str, status: str) -> None:
    db.execute("UPDATE claims SET status=? WHERE id=?", (status, cid))


def record(path: Path, cid: str, outcome: str, proposal: Reason):
    details = {"outcome": outcome, **proposal.model_dump()}
    with transaction(path, cid) as db:
        current = state(db, cid)
        if current["decision"] == details:
            return {"decision": details, "status": claim_row(db, cid)["status"]}
        if not current["thread_id"] or current["decision"]:
            raise HTTPException(409, "Claim cannot accept this decision")
        headings = setting(db, "wording")["text"].splitlines()
        if f"## {proposal.section}" not in headings:
            raise HTTPException(422, "Cite a section heading from the policy wording")
        status = "decided"
        if isinstance(proposal, Approval):
            status = (
                "waiting_for_sign_off"
                if proposal.amount_cents > setting(db, "limit_cents")
                else "in_progress"
            )
        db.execute("INSERT INTO decisions VALUES (?,?)", (cid, json.dumps(details)))
        change_status(db, cid, status)
        return {"decision": details, "status": status}


def workflow(path: Path) -> APIRouter:
    router = APIRouter(prefix="/api/claims/{claim_id}")

    @router.post("/start", operation_id="start_claim", status_code=202)
    def start(claim_id: str):
        """Acquire a waiting claim for processing."""
        with transaction(path, claim_id) as db:
            if (
                state(db, claim_id)["thread_id"]
                or claim_row(db, claim_id)["status"] != "waiting"
            ):
                raise HTTPException(409, "Claim already started")
            thread_id = str(uuid4())
            db.execute("INSERT INTO runs VALUES (?,?)", (claim_id, thread_id))
            change_status(db, claim_id, "in_progress")
            return {"thread_id": thread_id}

    @router.post("/approve", operation_id="approve_claim")
    def approve(claim_id: str, body: Approval):
        """Record a reasoned approval and proposed payout."""
        return record(path, claim_id, "approve", body)

    @router.post("/decline", operation_id="decline_claim")
    def decline(claim_id: str, body: Reason):
        """Record a reasoned decline."""
        return record(path, claim_id, "decline", body)

    @router.post("/refer", operation_id="refer_claim")
    def refer(claim_id: str, body: Reason):
        """Record why a handler must review the claim."""
        return record(path, claim_id, "refer", body)

    add_payment_routes(router, path)
    return router


def add_payment_routes(router: APIRouter, path: Path) -> None:
    @router.post("/sign-off", operation_id="sign_off_claim")
    def sign(claim_id: str, body: Signature):
        """Sign off the recorded amount for an over-limit approval."""
        with transaction(path, claim_id) as db:
            approved = {
                h["handler_id"]
                for h in setting(db, "handlers")
                if h["can_approve_over_limit"]
            }
            if body.handler_id not in approved:
                raise HTTPException(422, "Choose an authorized handler")
            s = state(db, claim_id)
            if s["signature"] and s["signature"]["handler_id"] == body.handler_id:
                return s["signature"]
            if (
                claim_row(db, claim_id)["status"] != "waiting_for_sign_off"
                or s["signature"]
            ):
                raise HTTPException(409, "Claim cannot be signed")
            db.execute(
                "INSERT INTO signatures VALUES (?,?,?)",
                (claim_id, body.handler_id, s["decision"]["amount_cents"]),
            )
            change_status(db, claim_id, "in_progress")
            return state(db, claim_id)["signature"]

    @router.post("/payment", operation_id="pay_claim")
    def pay(claim_id: str, body: Payment):
        """Record one simulated payment for an eligible approval."""
        with transaction(path, claim_id) as db:
            s = state(db, claim_id)
            decision = s["decision"] or {}
            if decision.get("amount_cents") != body.amount_cents:
                raise HTTPException(409, "Amount must match an approval")
            if body.amount_cents > setting(db, "limit_cents") and not s["signature"]:
                raise HTTPException(409, "Handler sign-off required")
            if not s["receipt"]:
                db.execute(
                    "INSERT INTO payments VALUES (?,?,?)",
                    (claim_id, str(uuid4()), body.amount_cents),
                )
                change_status(db, claim_id, "decided")
            return state(db, claim_id)["receipt"]
