"""Size confirmations need user text, not catalog options or a model default."""

import re
import unicodedata

from pydantic import Field

from llm_service.schemas import Size, StrictModel


class SizeInstruction(StrictModel):
    # Concrete list/object shapes avoid picking the first nullable enum value.
    quote: str
    values: list[Size] = Field(max_length=5)


SIZE_INSTRUCTIONS = """
SIZE SOURCE RULE (internal extraction, not new public fields):
Your hard.size is ALWAYS {values: [...], quote: "..."}, never a scalar or null.
Catalog sizes and the welcome example are OPTIONS, not the shopper's answer.
If the user has not provided a size, use values=[], quote="", and ask what size
they want. NEVER default to XS, the first available size, M, or Any size.
For an unchanged size, use values=[], quote=""; Python preserves only a previously
CONFIRMED size. Unconfirmed starting-product suggestions are not permission.
For a new specific size, values=["M"] and quote an EXACT substring of raw_request
that states it, e.g. "size M", "M號", "medium", or standalone "M". Keep the quote's
original case/language. The quote must support the sizes, not just say "black dress".
For alternatives, e.g. "S or M", values=["S", "M"] and quote that phrase. Ask the
shopper to choose one; do not confirm size. No multi-size public field is supported.
For explicit Any size, values=[] and quote the phrase saying any size/no size
preference; confirm size. It must actually refer to SIZE, not "any color".
For explicitly clearing/resetting size, values=[] and quote the clearing/reset
request, without confirming size. Never quote an unrelated quantity/budget answer
as a size reset. Empty quote otherwise means unchanged/missing.
If a size expression cannot be mapped confidently to XS/S/M/L/XL, leave size
unanswered and ask for a catalog size in the user's language. Do not infer from
height, weight, garment style, stock, catalog ordering or another hard requirement.
Examples: "i want to buy a black dress" -> {values: [], quote: ""}; ask size,
quantity and budget. "size M" -> {values: ["M"], quote: "size M"}.
Your reply must describe only supplied/previously confirmed choices, and ask for
missing decisions. Never say "noted XS" or suggest readiness for an unknown size.
"""

_ALIASES = {
    "extra small": "XS",
    "extra-small": "XS",
    "extrasmall": "XS",
    "small": "S",
    "medium": "M",
    "large": "L",
    "extra large": "XL",
    "extra-large": "XL",
    "extralarge": "XL",
    "特小號": "XS",
    "特小号": "XS",
    "特小碼": "XS",
    "特小码": "XS",
    "小號": "S",
    "小号": "S",
    "小碼": "S",
    "小码": "S",
    "中號": "M",
    "中号": "M",
    "中碼": "M",
    "中码": "M",
    "大號": "L",
    "大号": "L",
    "大碼": "L",
    "大码": "L",
    "加大號": "XL",
    "加大号": "XL",
    "加大碼": "XL",
    "加大码": "XL",
    "特大號": "XL",
    "特大号": "XL",
    "特大碼": "XL",
    "特大码": "XL",
    "pequeño": "S",
    "pequeña": "S",
    "mediano": "M",
    "mediana": "M",
    "grande": "L",
    "petit": "S",
    "petite": "S",
    "moyen": "M",
    "moyenne": "M",
    "grand": "L",
}
_WORDS = sorted([*list(_ALIASES), "XS", "XL", "S", "M", "L"], key=len, reverse=True)
# ASCII boundaries allow M號 while excluding the s in dress, S in SGD and m in I'm.
_SIZE_WORD = re.compile(
    r"(?<![a-z0-9_'’])(?:" + "|".join(re.escape(word) for word in _WORDS) + r")(?![a-z0-9_'’])",
    re.IGNORECASE,
)
_ANY_SIZE = re.compile(
    r"\bany\s+size\b|\bno\s+size\s+preference\b|\bsize\s+(?:doesn['’]?t|does\s+not)\s+matter\b"
    r"|不限(?:尺寸|尺碼|尺码)|(?:尺寸|尺碼|尺码)不限|任何尺寸|任意尺寸|尺寸都可以"
    r"|\bcualquier\s+talla\b|n['’]importe\s+quelle\s+taille",
    re.IGNORECASE,
)
_CLEAR_SIZE = re.compile(
    r"\b(?:start fresh|start over|reset everything)\b|重新開始|重新开始|全部重設|全部重置"
    r"|\b(?:clear|reset|remove|forget|delete|unset)\s+(?:(?:my|the|current|selected)\s+)*size\b"
    r"|\bsize\s*(?::|=)?\s*(?:not decided|undecided|unanswered)\b"
    r"|(?:清除|清空|重設|重置|取消|移除)(?:目前|我的|已選的)?(?:尺寸|尺碼|尺码)"
    r"|(?:尺寸|尺碼|尺码)(?:還沒決定|尚未決定|未定)"
    r"|\b(?:borrar|eliminar|restablecer)\s+(?:la\s+)?talla\b"
    r"|\b(?:effacer|supprimer|réinitialiser)\s+(?:la\s+)?taille\b",
    re.IGNORECASE,
)
_SIZE_TOPIC = re.compile(r"\b(?:size|talla|taille)\b|尺寸|尺碼|尺码", re.IGNORECASE)
_KEEP_SIZE = re.compile(
    r"\b(?:same size|keep (?:my |the )?size|do not change (?:my |the )?size)\b"
    r"|尺寸不變|尺寸不变|維持尺寸|保留尺寸|\b(?:misma talla|même taille)\b",
    re.IGNORECASE,
)


def quoted_sizes(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return {
        _ALIASES.get(match.group().casefold(), match.group().upper())
        for match in _SIZE_WORD.finditer(normalized)
    }


def resolve_size(
    instruction: SizeInstruction,
    raw_request: str,
    previous: Size | None,
    previously_confirmed: bool,
) -> tuple[Size | None, bool]:
    values = list(dict.fromkeys(instruction.values))
    quote = instruction.quote
    normalized_request = unicodedata.normalize("NFKC", raw_request)
    size_related = (
        _SIZE_TOPIC.search(normalized_request)
        or _ANY_SIZE.search(normalized_request)
        or _CLEAR_SIZE.search(normalized_request)
        or quoted_sizes(raw_request)
    )
    # Some completions repeat the already-confirmed value/old quote instead of
    # the unchanged-size sentinel. On an unrelated turn, carrying EXACTLY that
    # permission is safe; it cannot grant a new size, Any or a stale prefill.
    if (
        previously_confirmed
        and not size_related
        and (values == [previous] or (not values and quote not in raw_request))
    ):
        return previous, True
    if not quote:
        if values:
            raise ValueError("A new size needs user evidence")
        return (previous, True) if previously_confirmed else (None, False)
    if not quote.strip() or quote not in raw_request:
        raise ValueError("Size evidence must come from this user message")
    if not values:
        normalized = unicodedata.normalize("NFKC", quote)
        if _ANY_SIZE.search(normalized):
            return None, True
        if _KEEP_SIZE.search(normalized):
            return (previous, True) if previously_confirmed else (None, False)
        if _CLEAR_SIZE.search(normalized) or _SIZE_TOPIC.search(normalized) or quoted_sizes(quote):
            return None, False
        # A quantity-only turn such as "One" cannot revoke a confirmed M/Any.
        return (previous, True) if previously_confirmed else (None, False)
    if not set(values) <= quoted_sizes(quote):
        raise ValueError("The user quote does not support these sizes")
    if len(values) > 1:
        return None, False
    return values[0], True
