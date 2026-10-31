"""Ground unambiguous, standalone total-budget edits without changing unit caps."""

import re
import unicodedata
from decimal import Decimal

from llm_service.schemas import CollectionDraft

_TOTAL_EDIT = re.compile(
    r"(?:(?:(?:set|change|update)\s+)?(?:(?:my|the)\s+)?(?:total\s+)?budget"
    r"\s*(?:is|of|to|:|=)?\s*(?:SGD|S\$|\$)?\s*(?P<en>\d+(?:\.\d{1,2})?)"
    r"\s*(?:SGD|dollars)?"
    r"|(?:我的)?(?:總|总)?(?:預算|预算)\s*(?:是|為|为|:|=)?\s*"
    r"(?:SGD|新幣|新币|S\$|\$)?\s*(?P<zh>\d+(?:\.\d{1,2})?)\s*(?:元|新幣|新币)?)"
    r"[.!。！]?",
    re.IGNORECASE,
)


_BARE_AMOUNT = re.compile(
    r"(?:SGD|S\$|\$)?\s*(?P<amount>\d+(?:\.\d{1,2})?)\s*(?:SGD|dollars|元)?[.!。！]?",
    re.IGNORECASE,
)


def total_edit_amount(raw_request, *, allow_bare=False):
    text = unicodedata.normalize("NFKC", raw_request).strip()
    match = _TOTAL_EDIT.fullmatch(text)
    if match:
        return int(Decimal(match.group("en") or match.group("zh")) * 100)
    if allow_bare and (match := _BARE_AMOUNT.fullmatch(text)):
        return int(Decimal(match.group("amount")) * 100)
    return None


def apply_total_edit(draft, current, confirmed, raw_request, *, previous_confirmed=()):
    # A full match intentionally excludes dual caps, "each", negations, quoted
    # hypotheticals and multi-clause instructions; those remain model extraction.
    amount = total_edit_amount(raw_request)
    if amount is None:
        return draft, confirmed, False
    # The ENTIRE turn is a budget-only edit, so no other permission can change.
    fields = (
        current.model_dump()
        if current
        else {
            "slots": [
                {
                    "id": "slot1",
                    "hard": {
                        "category": None,
                        "color": None,
                        "size": None,
                        "qty": None,
                        "max_price": None,
                    },
                    "soft": [],
                }
            ],
            "max_total": None,
        }
    )
    fields["max_total"] = amount
    confirmations = [path for path in previous_confirmed if path != "max_total"] + ["max_total"]
    normalized = CollectionDraft.model_validate(fields)
    return normalized, confirmations, normalized != draft or set(confirmations) != set(confirmed)
