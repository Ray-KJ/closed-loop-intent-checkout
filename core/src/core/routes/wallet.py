"""The wallet routes: read the caller's wallet, and the demo-funds credit (contracts §5).

Both act only on the caller's wallet (D37). The demo-funds body is `{amount}`, integer
cents from 1 to 100000; anything else, a string or a float included, is FastAPI's
validation 422. It takes `Idempotency-Key` like `/approve-cart`; without one Core makes a
fresh key, so a retried request credits twice.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from datetime import datetime
from typing import Annotated, Literal, TypedDict

from fastapi import APIRouter, Depends
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, field_validator

from core import wallet
from core.db import get_conn
from core.routes.intents import IdempotencyKey
from core.users import caller, now, refusal

router = APIRouter()

Caller = Annotated[str, Depends(caller)]
Conn = Annotated[Connection, Depends(get_conn)]
Now = Annotated[datetime, Depends(now)]


class DemoFundsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)  # rule: demo_body_strict

    amount: int

    @field_validator("amount")
    @classmethod
    def _amount(cls, amount: int) -> int:
        if not 1 <= amount <= 100_000:  # rule: demo_amount_range
            raise ValueError("amount must be 1 to 100000 cents")
        return amount


class WalletEntry(TypedDict):
    entry_id: int
    account: str
    amount: int
    ref: int
    kind: Literal["credit", "seed", "hold", "release", "refund"]
    order_id: str | None
    at: str


class WalletView(TypedDict):
    balance: int
    escrow_held: int
    entries: list[WalletEntry]


@router.get("/wallet", response_model=WalletView)
def read_wallet(user_id: Caller, conn: Conn) -> dict:
    return wallet.wallet_view(conn, user_id)


@router.post("/wallet/demo-funds", response_model=WalletView)
def demo_funds(
    body: DemoFundsIn, user_id: Caller, conn: Conn, moment: Now, key: IdempotencyKey
) -> dict:
    try:
        return wallet.demo_funds(conn, user_id, body.amount, idempotency_key=key, now=moment)
    except wallet.DemoFundsRefused as e:
        raise refusal(409, e.reason) from e
