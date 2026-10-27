"""LLM service boundary. Provider connectivity exists; business routes are still pending."""

from fastapi import FastAPI, HTTPException

from llm_service.settings import GroqSettings


def create_app(settings: GroqSettings | None = None) -> FastAPI:
    settings = settings if settings is not None else GroqSettings.from_env()
    app = FastAPI(title="LLM service", version="0.1.0")

    @app.get("/health")
    def health() -> dict:
        # No provider request: configuration is not proof of credentials or availability.
        return {
            "status": "ok",
            "service": "llm",
            "provider": "groq",
            "model": settings.model if settings.configured else "not_configured",
            "provider_configured": settings.configured,
            "capabilities": [],
        }

    for path in ("/parse", "/agent/step", "/judge"):
        app.add_api_route(path, unavailable, methods=["POST"], status_code=501)
    return app


def unavailable() -> None:
    raise HTTPException(
        status_code=501,
        detail="This LLM operation is not implemented. Core must treat this as unavailable.",
    )


app = create_app()
