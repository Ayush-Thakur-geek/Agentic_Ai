import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from undercover.backend.main import create_app
from undercover.backend.records import DATA, connect


def test_seed_isolation_and_restart(tmp_path: Path) -> None:
    files = (
        "company.json",
        "policies.json",
        "customers.json",
        "handlers.json",
        "claims.json",
        "plans.json",
        "policy_wording.md",
    )
    for name in files:
        shutil.copyfile(DATA / name, tmp_path / name)
    for directory in ("evals", "security"):
        (tmp_path / directory).mkdir()
        (tmp_path / directory / "claims.json").write_text("INVALID")
    (tmp_path / "claims_manual.md").write_text("EXCLUDED")
    path = tmp_path / "test.db"
    app = create_app(path, tmp_path)
    with TestClient(app) as client:
        queue = client.get("/api/claims").json()
        assert len({row["claim_id"] for row in queue}) == 25
        assert {row["status"] for row in queue} == {"waiting"}
        record = client.get("/api/claims/CLM-1001").json()
        assert record["customer"]["customer_id"] == "CUS-3001"
        assert record["policy"]["policy_id"] == "POL-2001"
        assert record["customer"]["previous_claims"]
        assert record["documents"]
        assert client.get("/api/claims/unknown").status_code == 404
        assert (
            client.get("/api/wording").json()["text"]
            == (DATA / "policy_wording.md").read_text()
        )
        assert client.get("/api/instructions").json()["version"] == "1"
        assert len(client.get("/api/handlers").json()) == 3
        ops = [
            op
            for path_item in client.get("/openapi.json").json()["paths"].values()
            for op in path_item.values()
        ]
        assert len({op["operationId"] for op in ops}) == len(ops)
        assert all(op["description"] for op in ops)
        assert all(p["required"] for op in ops for p in op.get("parameters", []))
    with connect(path) as db:
        db.execute("UPDATE claims SET status='in_progress' WHERE id='CLM-1001'")
    with TestClient(app) as client:
        assert client.get("/api/claims/CLM-1001").json()["status"] == "in_progress"
        assert len(client.get("/api/claims").json()) == 25
