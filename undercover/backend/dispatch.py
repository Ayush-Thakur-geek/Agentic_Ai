import asyncio
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel

from undercover.agent.service import Coordinator

from .records import claim_row, connect
from .workflow import change_status, state, transaction


class Event(BaseModel):
    thread_id: str
    kind: str
    details: dict


def setup_events(db: sqlite3.Connection):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, claim_id TEXT,
            timestamp TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            kind TEXT, details TEXT);
        CREATE TABLE IF NOT EXISTS leaderboard (id INTEGER PRIMARY KEY, report TEXT);
    """)


def reporting(path: Path):
    router = APIRouter(prefix="/api")

    @router.get("/model-leaderboard", operation_id="get_leaderboard")
    def leaderboard():
        """Read the most recent aggregate development evaluation."""
        with connect(path) as db:
            row = db.execute(
                "SELECT report FROM leaderboard ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return json.loads(row[0]) if row else {"run": None, "models": []}

    @router.get("/claims/{claim_id}/events", operation_id="list_events")
    def events(claim_id: str):
        """Read the chronological activity for a claim."""
        with connect(path) as db:
            claim_row(db, claim_id)
            rows = db.execute(
                "SELECT * FROM events WHERE claim_id=? ORDER BY id", (claim_id,)
            )
            return [
                {**dict(row), "details": json.loads(row["details"])} for row in rows
            ]

    @router.post("/claims/{claim_id}/events", operation_id="append_event")
    def append(claim_id: str, body: Event):
        """Record an event on the owning conversation."""
        with transaction(path, claim_id) as db:
            if state(db, claim_id)["thread_id"] != body.thread_id:
                raise HTTPException(409, "Thread mismatch")
            db.execute(
                "INSERT INTO events(claim_id,kind,details) VALUES (?,?,?)",
                (claim_id, body.kind, json.dumps(body.details)),
            )
        return {"recorded": True}

    return router


class Dispatcher:
    def __init__(self, app: FastAPI, path: Path, coordinator: Coordinator):
        self.path = path
        self.app = app
        self.coordinator = coordinator
        self.tasks: dict[str, asyncio.Task] = {}
        self.workers = asyncio.Semaphore(coordinator.config.workers)

    async def execute(self, cid: str, thread: str):
        try:
            async with (
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=self.app), base_url="http://pilot"
                ) as api,
            ):
                report = (
                    (await api.get("/api/model-leaderboard")).raise_for_status().json()
                )
                self.coordinator.rank = {
                    r["model"]: i for i, r in enumerate(report["models"])
                }
                await self.coordinator.run(cid, thread, api)
        finally:
            self.tasks.pop(cid, None)

    def submit(self, cid: str, requested_thread: str | None = None):
        if not self.coordinator.config.models:
            raise HTTPException(
                503, "Configure verified free models before starting a claim"
            )
        with transaction(self.path, cid) as db:
            row = claim_row(db, cid)
            current = state(db, cid)
            if row["status"] not in {"waiting", "in_progress"}:
                raise HTTPException(
                    409, "Claim is already settled or waiting for sign-off"
                )
            if requested_thread and current["thread_id"] not in (
                None,
                requested_thread,
            ):
                raise HTTPException(409, "Claim belongs to a different thread")
            thread = current["thread_id"] or requested_thread or str(uuid4())
            if not current["thread_id"]:
                try:
                    db.execute("INSERT INTO runs VALUES (?,?)", (cid, thread))
                except sqlite3.IntegrityError as exc:
                    raise HTTPException(409, "Thread already assigned") from exc
        if cid not in self.tasks:
            self.tasks[cid] = asyncio.create_task(self.process(cid, thread))
        return {"thread_id": thread}

    async def process(self, cid, thread):
        async with self.workers:
            with transaction(self.path, cid) as db:
                if claim_row(db, cid)["status"] == "waiting":
                    change_status(db, cid, "in_progress")
            await self.execute(cid, thread)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def routes(self):
        router = APIRouter(prefix="/api")

        @router.post(
            "/claims/{claim_id}/process", status_code=202, operation_id="process_claim"
        )
        async def process(claim_id: str):
            """Start or resume the agent for one claim."""
            return self.submit(claim_id)

        @router.post(
            "/claims/{claim_id}/threads/{thread_id}/process",
            status_code=202,
            operation_id="process_claim_thread",
        )
        async def threaded(claim_id: str, thread_id: str):
            """Dispatch a claim with its caller-supplied conversation identifier."""
            return self.submit(claim_id, thread_id)

        @router.post("/queue/process", status_code=202, operation_id="process_queue")
        async def queue():
            """Distribute waiting claims to the worker pool."""
            with connect(self.path) as db:
                ids = [
                    row[0]
                    for row in db.execute(
                        "SELECT id FROM claims WHERE status='waiting'"
                    )
                ]
            return [self.submit(cid) for cid in ids]

        return router
