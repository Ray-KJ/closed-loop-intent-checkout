"""Service boundary only. Implement model calls here after the team chooses a provider."""

from fastapi import FastAPI, HTTPException

app = FastAPI(title="LLM service scaffold", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    # Liveness of the scaffold is distinct from a configured, working model.
    return {"status": "ok", "service": "llm", "model": "not_configured"}


def unavailable() -> None:
    raise HTTPException(
        status_code=501,
        detail="LLM provider integration is not implemented. Core must treat this as unavailable.",
    )


@app.post("/parse", status_code=501)
def parse() -> None:
    unavailable()


@app.post("/agent/step", status_code=501)
def agent_step() -> None:
    unavailable()


@app.post("/judge", status_code=501)
def judge() -> None:
    unavailable()
