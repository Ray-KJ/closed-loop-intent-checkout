"""One stateless action proposal. Core owns the loop, execution and every gate."""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from llm_service.agent_context import compact_request, exhausted_search
from llm_service.agent_prompt import INSTRUCTIONS
from llm_service.provider import GroqClient, ProviderUnavailable
from llm_service.schemas import Draft, PositiveInteger, StrictModel

PROMPT_VERSION = "agent-v2"

NonNegativeAmount = Annotated[int, Field(ge=0, le=2**53 - 1)]
NonBlank = Annotated[str, Field(min_length=1, pattern=r"\S")]


class SearchVariant(BaseModel):
    # Accept future metadata at the boundary; the private prompt keeps selection facts.
    model_config = ConfigDict(extra="allow", strict=True)
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

    variant_id: NonBlank
    color: str
    size: str
    price: NonNegativeAmount


class SearchProduct(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

    product_id: NonBlank
    prod_name: str
    category: str
    detail_desc: str
    seller_id: NonBlank
    variants: list[SearchVariant]


class HistoryEntry(StrictModel):
    # Past malformed proposals/rejection codes must survive intact so the model
    # can correct them. Do not parse them as today's valid output union.
    proposal: JsonValue
    results: list[SearchProduct]
    rejections: list[dict[str, JsonValue]]


class AgentRequest(Draft):
    seller_allowlist: list[NonBlank] | None
    history: list[HistoryEntry]

    @field_validator("seller_allowlist")
    @classmethod
    def nonempty_sellers(cls, sellers: list[str] | None) -> list[str] | None:
        if sellers == []:
            raise ValueError("Use null for any seller, or a non-empty allowlist")
        return sellers


class SearchFilters(StrictModel):
    # JSON generation requires every key; optional constraints are explicit nulls.
    q: str | None
    category: Literal["Trousers", "T-shirt", "Dress"] | None
    color: str | None
    size: str | None
    max_price: NonNegativeAmount | None


class SearchProposal(StrictModel):
    kind: Literal["search"]
    filters: SearchFilters
    rationale: str


class PickItem(StrictModel):
    slot: str
    variant_id: str
    qty: PositiveInteger


class PickProposal(StrictModel):
    kind: Literal["pick"]
    items: list[PickItem]
    rationale: str


AgentProposal = SearchProposal | PickProposal


class ExtractedStep(StrictModel):
    # Both payloads have concrete shapes during generation. kind selects the one
    # public action; unused fields are omitted, never executed.
    rationale: str
    kind: Literal["search", "pick"]
    filters: SearchFilters
    items: list[PickItem]


def agent_step(request: AgentRequest, client: GroqClient) -> AgentProposal:
    exhausted = exhausted_search(request)
    if exhausted is not None:
        filters, rationale = exhausted
        return SearchProposal(kind="search", filters=SearchFilters(**filters), rationale=rationale)
    completion = client.complete_json(
        [
            {"role": "system", "content": INSTRUCTIONS},
            {
                "role": "user",
                "content": json.dumps(
                    compact_request(request), ensure_ascii=False, separators=(",", ":")
                ),
            },
        ],
        ExtractedStep,
        name="agent_step",
        max_tokens=768,
    )
    # Shape validation lives here; catalog membership, slot/quantity fit, sellers,
    # hard checks, soft verdicts and payment remain independently enforced in Core.
    # Do not silently fix a proposal or hide Core's semantic rejection feedback.
    result = completion.value
    if result.kind == "search" and not result.items:
        return SearchProposal(kind="search", filters=result.filters, rationale=result.rationale)
    if result.kind == "pick":
        return PickProposal(kind="pick", items=result.items, rationale=result.rationale)
    raise ProviderUnavailable("invalid_response")
