"""Who is calling, and the request plumbing every user-facing route shares (D27, D37).

caller reads `X-Demo-User` and accepts only a user in `users`; a missing header or an
unknown user is a 401 `unknown_user` (contracts §5 "Who is calling"). `user_id` is never
read from a request body.

Every refusal Core decides is an HTTPException whose `detail` is `{"reasons": [...]}`
(plus `field` and `allowed` for `unknown_value`, `field` and `value` for `parse_invalid`):
FastAPI's own handler renders it as `{"detail": {...}}`, the contract's error body (D39).
A ValidationError raised inside a route becomes FastAPI's validation 422 instead, through
validation_422, since it is about what the client sent.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from datetime import datetime
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from psycopg import Connection
from pydantic import ValidationError

from core.db import get_conn


def refusal(status: int, reason: str, **extra: object) -> HTTPException:
    """Core's refusal with one reason, for the caller to raise."""
    return refusals(status, [reason], **extra)


def refusals(status: int, reasons: list[str], **extra: object) -> HTTPException:
    """Core's refusal with every failing reason (only /register lists more than one)."""
    return HTTPException(status_code=status, detail={"reasons": list(reasons), **extra})


def validation_422(error: ValidationError) -> RequestValidationError:
    """FastAPI's validation 422 for a body a route validated itself; `loc` starts at "body"."""
    errors = error.errors(include_url=False, include_context=False)
    return RequestValidationError([{**e, "loc": ("body", *e["loc"])} for e in errors])


def caller(
    conn: Annotated[Connection, Depends(get_conn)],
    x_demo_user: Annotated[str | None, Header()] = None,
) -> str:
    """FastAPI dependency: the calling user's id. Raises the 401 `unknown_user` refusal."""
    row = None
    if x_demo_user is not None:
        row = conn.execute("SELECT user_id FROM users WHERE user_id = %s", [x_demo_user]).fetchone()
    if row is None:  # rule: unknown_user
        raise refusal(401, "unknown_user")
    return x_demo_user


def now(request: Request) -> datetime:
    """FastAPI dependency: the app's clock. Every route reads the time only through it."""
    return request.app.state.clock()
