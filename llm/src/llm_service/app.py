"""Core-facing stateless parsing, soft judgement and single-step agent proposals."""

import logging
from collections.abc import Callable

from fastapi import FastAPI, HTTPException

from llm_service.agent import AgentProposal, AgentRequest, agent_step
from llm_service.collection import collect_request
from llm_service.judge import JudgeRequest, JudgeResult, judge_request
from llm_service.parser import parse_request
from llm_service.provider import GroqClient, ProviderUnavailable
from llm_service.schemas import CollectionResult, CollectRequest, ParseRequest, ParseResult
from llm_service.settings import GroqSettings

logger = logging.getLogger(__name__)


def create_app(
    settings: GroqSettings | None = None,
    *,
    provider_factory: Callable[[GroqSettings], GroqClient] = GroqClient,
) -> FastAPI:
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
            "capabilities": ["parse", "judge", "agent_step"],
        }

    @app.post("/parse", response_model=ParseResult | CollectionResult)
    def parse(body: CollectRequest | ParseRequest) -> ParseResult | CollectionResult:
        try:
            with provider_factory(settings) as client:
                if isinstance(body, CollectRequest):
                    return collect_request(body, client)
                return parse_request(body, client)
        except ProviderUnavailable as error:
            logger.warning("Parse unavailable: %s stage=%s", error.reason, error.stage)
            raise HTTPException(
                status_code=503,
                detail={"reasons": ["llm_unavailable"]},
            ) from None

    @app.post("/judge", response_model=list[JudgeResult])
    def judge(body: JudgeRequest) -> list[JudgeResult]:
        try:
            with provider_factory(settings) as client:
                return judge_request(body, client)
        except ProviderUnavailable as error:
            logger.warning("Judge unavailable: %s stage=%s", error.reason, error.stage)
            raise HTTPException(
                status_code=503,
                detail={"reasons": ["llm_unavailable"]},
            ) from None

    @app.post("/agent/step", response_model=AgentProposal)
    def step(body: AgentRequest) -> AgentProposal:
        try:
            with provider_factory(settings) as client:
                return agent_step(body, client)
        except ProviderUnavailable as error:
            logger.warning("Agent step unavailable: %s stage=%s", error.reason, error.stage)
            raise HTTPException(
                status_code=503,
                detail={"reasons": ["llm_unavailable"]},
            ) from None

    return app


app = create_app()
