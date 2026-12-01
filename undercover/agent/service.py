import os

import httpx


def run(claim_id: str, thread_id: str) -> dict[str, str]:
    """Check service availability for the requested claim conversation."""
    base = os.getenv("UNDERCOVER_API_URL", "http://127.0.0.1:8000")
    response = httpx.get(f"{base}/api/health", timeout=5)
    response.raise_for_status()
    return {"claim_id": claim_id, "thread_id": thread_id, **response.json()}
