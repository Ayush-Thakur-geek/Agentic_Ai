import httpx
import pytest

from undercover.agent.service import run


def test_run(monkeypatch: pytest.MonkeyPatch) -> None:
    def health(url: str, timeout: int) -> httpx.Response:
        assert url.endswith("/api/health")
        return httpx.Response(
            200, json={"status": "ok"}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx, "get", health)
    assert run("claim", "thread") == {
        "claim_id": "claim",
        "thread_id": "thread",
        "status": "ok",
    }
