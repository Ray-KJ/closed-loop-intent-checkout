"""Resolve narrow follow-ups from confirmed state, without guessing other answers."""

import re
import unicodedata

from llm_service.collection_budget import total_edit_amount
from llm_service.schemas import MAX_SAFE_INTEGER

_KEEP = (
    r"(?:(?:yes[, ]+)?(?:i\s+(?:want|would like)\s+to\s+)?keep\s+"
    r"(?:it|everything|(?:the\s+)?current\s+(?:brief|purchase|requirements)|"
    r"(?:those|these|the|my)\s+(?:requirements|conditions))"
    r"(?:\s+(?:like\s+now|as\s+(?:now|it\s+is)|unchanged))?"
    r"|(?:我要|我想|請)?(?:保留|維持)(?:目前|現在|原本|現有|這些|這個|先前)?"
    r"(?:的)?(?:條件|需求|草稿|購買)?(?:不變|就好)?)"
)
_KEEP_ONLY = re.compile(_KEEP + r"[.!。！]?", re.IGNORECASE)
_KEEP_BUDGET = re.compile(_KEEP + r"\s*[,，;；]\s*(?:i\s+mean\s+)?(?P<budget>.+)", re.IGNORECASE)


def resolve_followup(request, current, missing):
    """Return an unchanged/total-only draft and confirmations, or defer to extraction."""
    if current is None or not current.slots:
        return None
    text = unicodedata.normalize("NFKC", request.raw_request).strip()
    keep = bool(_KEEP_ONLY.fullmatch(text))
    kept_budget = _KEEP_BUDGET.fullmatch(text)
    if kept_budget:
        amount = total_edit_amount(kept_budget.group("budget"))
        keep = amount is not None
    else:
        # A bare number answers budget only when it is the sole missing choice.
        amount = total_edit_amount(text, allow_bare=missing == ["budget"])
    if not keep and (request.pending_switch or amount is None):
        return None
    if amount is not None and not 0 < amount <= MAX_SAFE_INTEGER:
        return None
    result = current.model_copy(deep=True)
    confirmed = list(request.confirmed_fields)
    if amount is not None:
        result.max_total = amount
        if "max_total" not in confirmed:
            confirmed.append("max_total")
    return result, confirmed
