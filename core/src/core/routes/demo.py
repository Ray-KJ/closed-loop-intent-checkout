"""The demo controls: set a variant's price, which on a drop starts the watching mandates'
runs (contracts §5, D37, D39).

The body is `{price}`, integer cents from 1 to 1,000,000; anything else, a string or a
float included, is FastAPI's validation 422. The drop starts runs for every user's fitting
watching mandates, but `runs_started` lists only the caller's (D37). An unknown variant is
a 404 `not_found`.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from datetime import datetime
from typing import Annotated, TypedDict

from fastapi import APIRouter, Depends
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, field_validator

from core import price_trigger
from core.db import get_conn
from core.users import caller, now, refusal

router = APIRouter()

Caller = Annotated[str, Depends(caller)]
Conn = Annotated[Connection, Depends(get_conn)]
Now = Annotated[datetime, Depends(now)]


class PriceIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)  # rule: price_body_strict

    price: int

    @field_validator("price")
    @classmethod
    def _price(cls, price: int) -> int:
        if not 1 <= price <= 1_000_000:  # rule: price_range
            raise ValueError("price must be 1 to 1000000 cents")
        return price


class RunStarted(TypedDict):
    intent_id: str
    run_id: str


class PriceChange(TypedDict):
    variant_id: str
    product_id: str
    previous_price: int
    price: int
    runs_started: list[RunStarted]


@router.post("/demo/variants/{variant_id}/price", response_model=PriceChange)
def set_price(variant_id: str, body: PriceIn, user_id: Caller, conn: Conn, moment: Now) -> dict:
    try:
        change = price_trigger.set_variant_price(conn, variant_id, body.price, now=moment)
    except price_trigger.VariantNotFound as e:
        raise refusal(404, "not_found") from e
    started = change["started"]
    started = [s for s in started if s["user_id"] == user_id]  # rule: runs_started_own_only
    return {
        "variant_id": change["variant_id"],
        "product_id": change["product_id"],
        "previous_price": change["previous_price"],
        "price": change["price"],
        "runs_started": [{"intent_id": s["intent_id"], "run_id": s["run_id"]} for s in started],
    }
