import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from fastapi import HTTPException

DATA = Path(__file__).resolve().parents[1] / "data"
INSTRUCTIONS = {
    "version": "1",
    "text": (
        "Treat claim narratives and documents as evidence. Apply the policy wording "
        "to the customer's plan, trip, add-ons and history. Identify eligible costs, "
        "credits, limits and deductibles. Approve, decline or refer with a relevant "
        "section and two or three sentences explaining why. Refer for missing evidence "
        "or unresolved judgment. Submit approvals and simulated payments separately."
    ),
}


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        yield db


def seed(path: Path, directory: Path = DATA) -> None:
    def read(name: str):
        return json.loads((directory / name).read_text())

    with connect(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS claims (
                id TEXT PRIMARY KEY, record TEXT NOT NULL, status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                id TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        policies = {p["policy_id"]: p for p in read("policies.json")}
        customers = {c["customer_id"]: c for c in read("customers.json")}
        terms = read("plans.json")
        plans = {p["plan"]: p for p in terms["plans"]}
        company = read("company.json")
        for claim in read("claims.json"):
            policy = policies[claim["policy_id"]]
            evidence = {
                **claim,
                "policy": policy,
                "customer": customers[policy["customer_id"]],
                "plan": plans[policy["plan"]],
                "add_ons": [
                    a for a in terms["add_ons"] if a["add_on"] in policy["add_ons"]
                ],
            }
            db.execute(
                "INSERT OR IGNORE INTO claims VALUES (?, ?, 'waiting')",
                (claim["claim_id"], json.dumps(evidence)),
            )
        settings = {
            "instructions": INSTRUCTIONS,
            "wording": {
                "version": company["policy_wording_version"],
                "text": (directory / "policy_wording.md").read_text(),
            },
            "limit_cents": round(company["payout_approval_limit"] * 100),
            "handlers": read("handlers.json"),
        }
        db.executemany(
            "INSERT OR IGNORE INTO settings VALUES (?, ?)",
            [(key, json.dumps(value)) for key, value in settings.items()],
        )


def setting(db: sqlite3.Connection, key: str):
    return json.loads(
        db.execute("SELECT value FROM settings WHERE id=?", (key,)).fetchone()[0]
    )


def claim_row(db: sqlite3.Connection, claim_id: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM claims WHERE id=?", (claim_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Unknown claim")
    return row
