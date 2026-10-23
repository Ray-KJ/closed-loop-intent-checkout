"""The order routes: list, detail, and the ship and deliver simulators (contracts §5, §6).

`GET /orders` and `GET /orders/{id}` answer only for the caller's orders; another user's is
a 404 like a missing one (D37). Ship and deliver stand in for the seller and the carrier,
so they need a known caller but no ownership (D37). The deliver body is `{matches: bool}`;
anything else, the string "true" or the integer 1 included, is FastAPI's validation 422.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from datetime import datetime
from typing import Annotated, TypedDict

from fastapi import APIRouter, Depends
from psycopg import Connection
from pydantic import BaseModel, ConfigDict

from core import fulfilment, orders
from core.db import get_conn
from core.routes.intents import LogEntry
from core.users import caller, now, refusal

router = APIRouter()

Caller = Annotated[str, Depends(caller)]
Conn = Annotated[Connection, Depends(get_conn)]
Now = Annotated[datetime, Depends(now)]


class DeliverIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)  # rule: deliver_body_strict

    matches: bool


class OrderItem(TypedDict):
    slot: str
    product_id: str
    variant_id: str
    prod_name: str
    category: str
    color: str
    size: str
    qty: int
    unit_price: int
    image_url: str | None


class OrderView(TypedDict):
    order_id: str
    intent_id: str
    cart_hash: str
    amount: int
    escrow: str
    shipped_at: str | None
    delivered_at: str | None
    created_at: str
    status: str
    mode: str
    seller_id: str
    seller_name: str
    items: list[OrderItem]


class OrderList(TypedDict):
    orders: list[OrderView]


class OrderDetail(OrderView):
    verdict: dict | None
    log: list[LogEntry]


def _refused(e: Exception) -> Exception:
    if isinstance(e, orders.OrderNotFound):
        return refusal(404, "not_found")
    return refusal(409, e.reason)


@router.get("/orders", response_model=OrderList)
def list_orders(user_id: Caller, conn: Conn) -> dict:
    return {"orders": orders.list_orders(conn, user_id)}


@router.get("/orders/{order_id}", response_model=OrderDetail)
def read_order(order_id: str, user_id: Caller, conn: Conn) -> dict:
    try:
        return orders.order_detail(conn, order_id, user_id)
    except orders.OrderNotFound as e:
        raise _refused(e) from e


@router.post("/orders/{order_id}/ship", response_model=OrderView, dependencies=[Depends(caller)])
def ship_order(order_id: str, conn: Conn, moment: Now) -> dict:
    try:
        fulfilment.ship(conn, order_id, now=moment)
    except (orders.OrderNotFound, fulfilment.OrderRefused) as e:
        raise _refused(e) from e
    return orders.order_view(conn, order_id)


@router.post("/orders/{order_id}/deliver", response_model=OrderView, dependencies=[Depends(caller)])
def deliver_order(order_id: str, body: DeliverIn, conn: Conn, moment: Now) -> dict:
    try:
        fulfilment.deliver(conn, order_id, matches=body.matches, now=moment)
    except (orders.OrderNotFound, fulfilment.OrderRefused) as e:
        raise _refused(e) from e
    return orders.order_view(conn, order_id)
