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


def apply_total_edit(draft, current, confirmed, raw_request, *, previous_confirmed=()):
    # A full match intentionally excludes dual caps, "each", negations, quoted
    # hypotheticals and multi-clause instructions; those remain model extraction.
    match = _TOTAL_EDIT.fullmatch(unicodedata.normalize("NFKC", raw_request).strip())
    if match is None:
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
    amount = match.group("en") or match.group("zh")
    fields["max_total"] = int(Decimal(amount) * 100)
    confirmations = [path for path in previous_confirmed if path != "max_total"] + ["max_total"]
    normalized = CollectionDraft.model_validate(fields)
    return normalized, confirmations, normalized != draft or set(confirmations) != set(confirmed)
