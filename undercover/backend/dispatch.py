import asyncio
import json
import logging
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
        CREATE TABLE IF NOT EXISTS model_health (id TEXT PRIMARY KEY, record TEXT);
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


def recover_interrupted(db: sqlite3.Connection):
    """Return unfinished runs to the retry queue when the single dispatcher starts."""
    db.execute("""UPDATE claims SET status='waiting'
        WHERE status='in_progress' AND id IN (SELECT claim_id FROM runs)
        AND id NOT IN (SELECT claim_id FROM decisions)""")


class Dispatcher:
    def __init__(self, app: FastAPI, path: Path, coordinator: Coordinator):
        self.path = path
        self.app = app
        self.coordinator = coordinator
        self.batch: asyncio.Task | None = None
        self.batch_entries: list[dict] = []
        self.tasks: dict[str, asyncio.Task] = {}
        self.workers = asyncio.Semaphore(coordinator.config.workers)

    async def execute(self, cid: str, thread: str):
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://pilot"
            ) as api,
        ):
            report = (await api.get("/api/model-leaderboard")).raise_for_status().json()
            self.coordinator.rank = {
                r["model"]: i for i, r in enumerate(report["models"])
            }
            await self.coordinator.run(cid, thread, api)

    def reserve(self, cid: str, requested_thread: str | None = None):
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
        return thread

    def submit(self, cid: str, requested_thread: str | None = None):
        thread = self.reserve(cid, requested_thread)
        self.launch(cid, thread)
        return {"thread_id": thread}

    def launch(self, cid: str, thread: str):
        if cid not in self.tasks:
            self.tasks[cid] = asyncio.create_task(self.process(cid, thread))
        return self.tasks[cid]

    async def process(self, cid, thread):
        try:
            await self.coordinator.health.wait_ready()
            async with self.workers:
                await self.coordinator.health.wait_ready()
                with transaction(self.path, cid) as db:
                    if claim_row(db, cid)["status"] == "waiting":
                        change_status(db, cid, "in_progress")
                await self.execute(cid, thread)
        except (httpx.HTTPError, ValueError, sqlite3.Error) as exc:
            logging.getLogger(__name__).exception("Claim processing failed for %s", cid)
            with connect(self.path) as db:
                db.execute(
                    "INSERT INTO events(claim_id,kind,details) VALUES (?,'failed',?)",
                    (cid, json.dumps({"message": type(exc).__name__})),
                )
        finally:
            self.tasks.pop(cid, None)
            with transaction(self.path, cid) as db:
                current = state(db, cid)
                if not current["decision"]:
                    change_status(db, cid, "waiting")
        return bool(current["decision"])

    def start_batch(self):
        if self.batch and not self.batch.done():
            return self.batch_entries
        with connect(self.path) as db:
            rows = db.execute("""SELECT c.id, EXISTS(
                    SELECT 1 FROM events WHERE claim_id=c.id) AS attempted
                FROM claims c WHERE c.status IN ('waiting','in_progress')
                AND NOT EXISTS (SELECT 1 FROM decisions WHERE claim_id=c.id)
                ORDER BY attempted DESC,c.id""").fetchall()
        groups: dict[int, list] = {}
        self.batch_entries = []
        for row in rows:
            cid = row["id"]
            thread = self.reserve(cid)
            groups.setdefault(row["attempted"], []).append((cid, thread))
            self.batch_entries.append({"thread_id": thread})
        if rows and not self.tasks:
            self.coordinator.health.prepare_batch()
        self.batch = asyncio.create_task(self.drain(groups))
        return self.batch_entries

    async def drain(self, groups):
        size = self.coordinator.config.workers
        for entries in groups.values():
            for offset in range(0, len(entries), size):
                if not await self.drain_group(entries[offset : offset + size]):
                    return

    async def drain_group(self, entries):
        ready_retries = 0
        while True:
            pending = []
            for cid, thread in entries:
                with connect(self.path) as db:
                    if state(db, cid)["decision"]:
                        continue
                pending.append(self.launch(cid, thread))
            if all(await asyncio.gather(*pending)):
                return True
            if self.coordinator.health.healthy():
                if ready_retries:
                    return False
                ready_retries += 1
                continue
            await self.coordinator.health.wait_ready()
            ready_retries = 0

    async def close(self):
        if self.batch and not self.batch.done():
            self.batch.cancel()
            await asyncio.gather(self.batch, return_exceptions=True)
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.coordinator.health.close()

    def restore_health(self):
        with connect(self.path) as db:
            snapshot = {
                row["id"]: json.loads(row["record"])
                for row in db.execute("SELECT * FROM model_health")
            }
        self.coordinator.health.restore(snapshot)
        self.coordinator.health.save = self.save_health
        if snapshot:
            self.coordinator.health.start()

    def save_health(self, snapshot: dict):
        with connect(self.path) as db:
            db.executemany(
                "INSERT OR REPLACE INTO model_health VALUES (?,?)",
                [(key, json.dumps(value)) for key, value in snapshot.items()],
            )

    def routes(self):
        router = APIRouter(prefix="/api")

        @router.get("/model-health", operation_id="get_model_health")
        def model_health():
            """Read model availability and scheduled retry times."""
            health = self.coordinator.health
            return [
                {
                    "model": m.model,
                    "provider": m.provider,
                    **health.entries[health.capacity.key(m)].model_dump(),
                    "probing": health.capacity.key(m) in health.tasks,
                }
                for m in self.coordinator.config.models
            ]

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
            return self.start_batch()

        return router
