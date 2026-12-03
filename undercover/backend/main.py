import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from undercover.agent.service import Coordinator, configuration

from .dispatch import Dispatcher, recover_interrupted, reporting, setup_events
from .records import DATA, claim_row, connect, seed, setting
from .workflow import setup, state, workflow


def create_app(
    path: Path, directory: Path = DATA, coordinator: Coordinator | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        seed(path, directory)
        with connect(path) as db:
            setup(db)
            setup_events(db)
            recover_interrupted(db)
        dispatcher.restore_health()
        yield
        await dispatcher.close()

    app = FastAPI(title="UnderCover", lifespan=lifespan)
    dispatcher = Dispatcher(app, path, coordinator or Coordinator(configuration()))
    app.include_router(dispatcher.routes())
    app.include_router(reporting(path))
    app.include_router(workflow(path))

    @app.get("/api/health", operation_id="get_health")
    def health() -> dict[str, str]:
        """Report whether the claims service is available."""
        return {"status": "ok"}

    @app.get("/api/claims", operation_id="list_claims")
    def claims():
        """List queue entries in claim identifier order."""
        with connect(path) as db:
            rows = db.execute("""SELECT id AS claim_id, status,
                              EXISTS(SELECT 1 FROM events WHERE claim_id=claims.id)
                              AS attempted,
                              json_extract(record,'$.summary') AS summary
                              FROM claims ORDER BY id""")
            return [{**dict(row), "attempted": bool(row["attempted"])} for row in rows]

    @app.get("/api/claims/{claim_id}", operation_id="get_claim")
    def detail(claim_id: str):
        """Read the evidence and workflow state for one claim."""
        with connect(path) as db:
            row = claim_row(db, claim_id)
            return {
                **json.loads(row["record"]),
                "status": row["status"],
                **state(db, claim_id),
            }

    @app.get("/api/wording", operation_id="get_wording")
    def wording():
        """Read the versioned policy wording."""
        with connect(path) as db:
            return setting(db, "wording")

    @app.get("/api/instructions", operation_id="get_instructions")
    def instructions():
        """Read the current claim handling instructions."""
        with connect(path) as db:
            return setting(db, "instructions")

    @app.get("/api/handlers", operation_id="list_handlers")
    def handlers():
        """List handlers available to sign a claim."""
        with connect(path) as db:
            return setting(db, "handlers")

    return app


app = create_app(Path(os.getenv("UNDERCOVER_DB", DATA.parent / "claims.sqlite3")))
