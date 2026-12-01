from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from undercover.backend.main import create_app

URL = "/api/claims/CLM-1001"
REASON = {
    "reason": "The policy covers the documented loss. The receipts support the amount.",
    "section": "3. Trip Delay",
}


@pytest.mark.parametrize("amount", [99999, 100000, 100001])
def test_payment(tmp_path: Path, amount: int) -> None:
    with TestClient(create_app(tmp_path / "pilot.db")) as client:
        with ThreadPoolExecutor(2) as pool:
            starts = list(
                pool.map(lambda _: client.post(URL + "/start").status_code, range(2))
            )
        assert sorted(starts) == [202, 409]
        req = {
            **REASON,
            "amount_cents": amount,
            "calculation": "Eligible expenses, in cents",
        }
        result = client.post(URL + "/approve", json=req).json()
        assert result["decision"]["outcome"] == "approve"
        assert client.get(URL).json()["receipt"] is None
        assert (
            client.post(URL + "/payment", json={"amount_cents": amount + 1}).status_code
            == 409
        )
        body = {"amount_cents": amount}
        if amount > 100000:
            assert result["status"] == "waiting_for_sign_off"
            assert client.post(URL + "/payment", json=body).status_code == 409
            signed = client.post(URL + "/sign-off", json={"handler_id": "HND-01"})
            assert signed.json()["amount_cents"] == amount
        with ThreadPoolExecutor(2) as pool:
            receipts = list(
                pool.map(
                    lambda _: client.post(URL + "/payment", json=body).json(), range(2)
                )
            )
        assert receipts[0]["receipt_id"] == receipts[1]["receipt_id"]
        assert client.post(URL + "/payment", json=body).json() == receipts[0]
        assert client.get(URL).json()["status"] == "decided"


@pytest.mark.parametrize("outcome", ["decline", "refer"])
def test_no_payment(tmp_path: Path, outcome: str) -> None:
    with TestClient(create_app(tmp_path / "pilot.db")) as client:
        client.post(URL + "/start")
        assert client.post(URL + "/" + outcome, json=REASON).status_code == 200
        assert (
            client.post(URL + "/payment", json={"amount_cents": 1}).status_code == 409
        )
