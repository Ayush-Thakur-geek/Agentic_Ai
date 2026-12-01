from fastapi import FastAPI

app = FastAPI(title="UnderCover")


@app.get("/api/health", operation_id="get_health")
def health() -> dict[str, str]:
    """Report whether the claims service is available."""
    return {"status": "ok"}
