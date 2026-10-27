"""Opt-in local chat adapter while Core's collection wrapper is pending.

Browser -> Vite -> preview adapter -> Core catalog options -> LLM -> Groq.
No DB credentials, provider keys, mandate writes or proxying arbitrary routes.
"""

import os
from collections.abc import Callable

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import Field, ValidationError

from llm_service.schemas import (
    CatalogOptions,
    CollectionDraft,
    CollectionResult,
    CollectRequest,
    StrictModel,
)


class CollectionContext(StrictModel):
    confirmed_fields: list[str] = Field(default_factory=list)
    pending_switch: bool = False


class PreviewRequest(StrictModel):
    raw_request: str = Field(min_length=1)
    current: CollectionDraft | None = None
    collection: CollectionContext


def unavailable(reason: str) -> HTTPException:
    return HTTPException(503, detail={"reasons": [reason]})


def create_app(
    *,
    core_url: str = "http://core:8000",
    llm_url: str = "http://llm:8001",
    client_factory: Callable[[], httpx.Client] = lambda: httpx.Client(
        timeout=httpx.Timeout(20, connect=3), follow_redirects=False
    ),
) -> FastAPI:
    app = FastAPI(title="Local collection preview (no purchase routes)")

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "collection-preview", "purchases": False}

    @app.post("/intents/parse")
    def collect(body: PreviewRequest, user: str = Header(alias="X-Demo-User")):
        with client_factory() as client:
            try:
                options_response = client.get(
                    f"{core_url}/catalog/options", headers={"X-Demo-User": user}
                )
            except httpx.HTTPError:
                raise unavailable("core_unavailable") from None
            if options_response.status_code in (401, 403):
                raise HTTPException(401, detail={"reasons": ["unknown_user"]})
            if not options_response.is_success:
                raise unavailable("core_unavailable")
            try:
                options = CatalogOptions.model_validate(options_response.json())
            except (ValueError, ValidationError):
                raise unavailable("core_unavailable") from None
            try:
                request = CollectRequest(
                    mode="collect",
                    raw_request=body.raw_request,
                    current=body.current,
                    confirmed_fields=body.collection.confirmed_fields,
                    pending_switch=body.collection.pending_switch,
                    catalog_options=options,
                )
            except ValidationError:
                raise HTTPException(
                    422, detail="Invalid collection draft or confirmations"
                ) from None
            try:
                response = client.post(f"{llm_url}/parse", json=request.model_dump())
            except httpx.HTTPError:
                raise unavailable("llm_unavailable") from None
            if not response.is_success:
                raise unavailable("llm_unavailable")
            try:
                result = CollectionResult.model_validate(response.json())
            except (ValueError, ValidationError):
                raise unavailable("llm_unavailable") from None
            return {"collection": result.model_dump()}

    return app


app = create_app(
    core_url=os.environ.get("PREVIEW_CORE_URL", "http://core:8000"),
    llm_url=os.environ.get("PREVIEW_LLM_URL", "http://llm:8001"),
)
