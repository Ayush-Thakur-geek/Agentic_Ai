import pytest

from undercover.agent import health


@pytest.fixture(autouse=True)
def stub_health_probe(monkeypatch: pytest.MonkeyPatch):
    async def respond(_model, _timeout=20):
        pass

    monkeypatch.setattr(health, "probe", respond)
