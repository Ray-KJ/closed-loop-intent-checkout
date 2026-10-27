"""Versioned color-name policy, not measured appearance or stock availability.

The model interprets language into per-slot selections. Python expands groups,
unions alternatives and applies exclusions using the caller's vocabulary only.
No substring matching against raw user text: negations, updates and slot ownership
remain language interpretation, not regex guesses over a conversation.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import Field, field_validator

from llm_service.schemas import Draft, StrictModel

POLICY_VERSION = "colors-v1"

ColorGroup = Literal[
    "dark",
    "light",
    "bright",
    "pastel",
    "neutral",
    "warm",
    "cool",
    "earth",
    "black",
    "white",
    "grey",
    "beige",
    "brown",
    "blue",
    "green",
    "orange",
    "pink",
    "purple",
    "red",
    "turquoise",
    "yellow",
    "other",
]

# These labels guide semantic extraction. Bare "blue" remains the exact color;
# only a family request such as "all blues" selects the blue group.
GROUP_ALIASES = {
    "dark": ["dark colors", "dark colours", "深色", "深色系"],
    "light": ["light colors", "light colours", "淺色", "浅色", "淺色系"],
    "bright": ["bright colors", "vivid colors", "鮮豔色", "鲜艳色", "亮色"],
    "pastel": ["pastel colors", "粉彩色", "柔和粉彩"],
    "neutral": ["neutral colors", "中性色"],
    "warm": ["warm colors", "暖色", "暖色系"],
    "cool": ["cool colors", "冷色", "冷色系"],
    "earth": ["earth tones", "大地色", "大地色系"],
    "black": ["black family", "黑色系"],
    "white": ["white family", "白色系"],
    "grey": ["all greys", "all grays", "grey family", "灰色系"],
    "beige": ["beige family", "米色系"],
    "brown": ["brown family", "棕色系", "咖啡色系"],
    "blue": ["all blues", "any shade of blue", "blue family", "所有藍色", "所有蓝色", "藍色系"],
    "green": ["all greens", "green family", "綠色系", "绿色系"],
    "orange": ["all oranges", "orange family", "橙色系", "橘色系"],
    "pink": ["all pinks", "pink family", "粉紅色系", "粉红色系"],
    "purple": ["all purples", "purple family", "紫色系"],
    "red": ["all reds", "red family", "紅色系", "红色系"],
    "turquoise": ["turquoise family", "青綠色系", "土耳其藍色系"],
    "yellow": ["all yellows", "yellow family", "黃色系", "黄色系"],
    "other": ["other catalog colors", "目錄的其他色分類"],
}

FAMILY_EXCEPTIONS = {
    "off white": "white",
    "greyish beige": "beige",
    "yellowish brown": "brown",
    "greenish khaki": "green",
}

CONCRETE_ALIASES = {
    "navy": "dark blue",
    "navy blue": "dark blue",
    "gray": "grey",
    "dark gray": "dark grey",
    "light gray": "light grey",
    "offwhite": "off white",
    "黑色": "black",
    "白色": "white",
    "米白色": "off white",
    "灰色": "grey",
    "深藍色": "dark blue",
    "深蓝色": "dark blue",
    "淺藍色": "light blue",
    "浅蓝色": "light blue",
}

SUBJECTIVE_GROUPS = {"bright", "pastel", "neutral", "warm", "cool", "earth"}

POLICY_NOTES = (
    "This is a proposed color-name grouping for review, not measured appearance. "
    "Dark = Black + every Dark-prefixed name. Light = White + Off White + every "
    "Light-prefixed name. Bright = the plain chromatic names (Blue, Green, Orange, "
    "Pink, Purple, Red, Turquoise, Yellow); it is not light. Pastel = Light-prefixed "
    "chromatic names. Neutral = black/white/grey/beige/brown families. Warm = "
    "red/orange/yellow/pink families; cool = blue/green/purple/turquoise families. "
    "Earth = beige/brown families + Greenish Khaki. These subjective defaults "
    "may overlap; explicitly describe them as suggestions that the shopper can "
    "change. Unknown catalog names remain available as exact colors but are not "
    "guessed into a hue family. Literal Other is not any color."
)


def _key(value: str) -> str:
    return " ".join(value.casefold().replace("-", " ").split())


def color_family(color: str) -> str | None:
    key = _key(color)
    if key in FAMILY_EXCEPTIONS:
        return FAMILY_EXCEPTIONS[key]
    for prefix in ("dark ", "light ", "other "):
        if key.startswith(prefix):
            key = key.removeprefix(prefix)
            break
    return (
        key
        if key in GROUP_ALIASES
        and key
        not in {
            "dark",
            "light",
            *SUBJECTIVE_GROUPS,
        }
        else None
    )


def expand_group(group: ColorGroup, colors: list[str]) -> list[str]:
    """Keep caller spelling and order; never emit an absent color."""
    selected = []
    chromatic = {"blue", "green", "orange", "pink", "purple", "red", "turquoise", "yellow"}
    for color in dict.fromkeys(colors):
        key, family = _key(color), color_family(color)
        if group == "dark":
            matches = key == "black" or key.startswith("dark ")
        elif group == "light":
            matches = key in {"white", "off white"} or key.startswith("light ")
        elif group == "bright":
            matches = key in chromatic
        elif group == "pastel":
            matches = key.startswith("light ") and family in chromatic
        elif group == "neutral":
            matches = family in {"black", "white", "grey", "beige", "brown"}
        elif group == "warm":
            matches = family in {"red", "orange", "yellow", "pink"}
        elif group == "cool":
            matches = family in {"blue", "green", "purple", "turquoise"}
        elif group == "earth":
            matches = family in {"beige", "brown"} or key == "greenish khaki"
        else:
            matches = family == group
        if matches:
            selected.append(color)
    return selected


def prompt_policy(colors: list[str]) -> dict:
    return {
        "version": POLICY_VERSION,
        "notes": POLICY_NOTES,
        "groups": {
            group: {"aliases": aliases, "colors": expand_group(group, colors)}
            for group, aliases in GROUP_ALIASES.items()
        },
        "concrete_aliases": CONCRETE_ALIASES,
    }


COLOR_INSTRUCTIONS = """
Colors are resolved in Python using the supplied color_policy. In YOUR model
output, each slot's hard.color is ONE instruction object, or null when unanswered
or unchanged. NEVER output a color array or an auxiliary color_selections field.
The caller's current draft uses the public color list/null format; your OUTPUT
instead uses this instruction object. Python turns it into the public color list.
This applies to EXACT colors as well as groups, even WITHOUT catalog_options.
Each instruction contains base, groups, colors, exclude_groups, exclude_colors.
It belongs to the containing slot; never put slot_id inside it.
base=selection replaces colors with the union of groups + exact colors;
base=current edits the current colors (for example remove Black/add White);
use it only if current actually contains that slot. For a full-text reparse with
current=null, reconstruct the final selection from ordered updates instead.
base=any means explicitly any color; exclusions restrict it to remaining supplied
colors. Populate unused lists as []. Do not infer any color from an unanswered
field. Preserve current slot colors when there is no color edit using hard.color=null.
Use groups only for requested families (all blues, dark colors, 深色系); bare Blue
is colors=["Blue"], navy is colors=["Dark Blue"]. Any color is base=any, NOT
group=other or colors=["Other"]. Use exact colors for exact exclusions: not White
does not exclude Off White, unless the user excludes the whole white family.
For 'dark blue' use the concrete Dark Blue, not dark union blue. For combined
tones within a hue (dark blues), select matching concrete colors, not a union.
Likewise 'dark cool colors' is an intersection: use its concrete matching names,
not the union of every dark color and every cool color.
For unions use multiple groups; exclusions are applied AFTER inclusion.
Respect ordered updates and per-slot ownership. Negated/hypothetical mentions or
product names do not themselves authorize a color edit. A later exact-color edit
replaces an earlier family, unless the shopper explicitly adds/removes colors.
With color_policy use its exact lists; do not invent members or broaden an empty
group to any. The resolved hard.color and reply must agree with this selection.
For every group-based suggestion, list ALL resolved exact names in reply and
invite checking/changing before signing. Subjective groups are explicitly proposed
defaults, not claims about measured product colors. With no policy, do not guess
family membership: ask for concrete shades. Concrete colors unavailable in the
catalog remain unresolved requested labels (Gold must not become Yellow).
An entirely unmatched group needs clarification; in collection mode leave color
unconfirmed. Color selections must not change budgets, qty, other fields or slots.
For unlisted subjective families (neon, metallic, jewel tones, etc), ask for exact
colors rather than inventing a group mapping; leave collection color unconfirmed.

Examples (internal hard.color field, NOT the public array):
New black T-shirt, even without catalog options:
{"base":"selection","groups":[],"colors":["Black"],
 "exclude_groups":[],"exclude_colors":[]}
Navy cotton joggers, size M, under $60, relaxed fit:
{"base":"selection","groups":[],"colors":["Dark Blue"],
 "exclude_groups":[],"exclude_colors":[]}
Change only color to White:
{"base":"selection","groups":[],"colors":["White"],
 "exclude_groups":[],"exclude_colors":[]}
All blues except Dark Blue, with supplied policy:
{"base":"selection","groups":["blue"],"colors":[],
 "exclude_groups":[],"exclude_colors":["Dark Blue"]}
Explicit any color: {"base":"any","groups":[],"colors":[],
 "exclude_groups":[],"exclude_colors":[]}
Only change quantity, preserving current colors: null
"""


class ColorInstruction(StrictModel):
    base: Literal["selection", "current", "any"]
    groups: list[ColorGroup]
    colors: list[str]
    exclude_groups: list[ColorGroup]
    exclude_colors: list[str]

    @field_validator("colors", "exclude_colors")
    @classmethod
    def nonblank_colors(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("Concrete color labels must not be blank")
        return values


class ColorSelection(ColorInstruction):
    # Assigned by Python, never generated as a second copy of the slot identity.
    slot_id: str = Field(min_length=1)


@dataclass(frozen=True)
class ResolvedColors:
    colors: list[str] | None
    needs_input: bool = False


def resolve_selection(
    selection: ColorSelection,
    available: list[str] | None,
    current: list[str] | None,
) -> ResolvedColors:
    """An empty or unknown group never grants permission for any color."""
    vocabulary = available or []
    canonical = {_key(color): color for color in vocabulary}

    def normalize(color: str) -> str:
        key = _key(color)
        return canonical.get(CONCRETE_ALIASES.get(key, key), color)

    if selection.base == "any" and (selection.groups or selection.colors):
        raise ValueError("Any-color cannot also specify inclusions")
    exclusions = {normalize(color) for color in selection.exclude_colors}
    for group in selection.exclude_groups:
        if available is None:
            return ResolvedColors(None, needs_input=True)
        exclusions.update(expand_group(group, vocabulary))
    if selection.base in {"any", "current"} and (selection.base == "any" or current is None):
        if not exclusions and not selection.groups and not selection.colors:
            return ResolvedColors(None)
        if available is None:
            return ResolvedColors(None, needs_input=True)
        included = list(vocabulary)
    else:
        included = list(current or []) if selection.base == "current" else []
    for group in selection.groups:
        matches = expand_group(group, vocabulary) if available is not None else []
        if not matches:
            return ResolvedColors(None, needs_input=True)
        included.extend(matches)
    included.extend(normalize(color) for color in selection.colors)
    resolved = list(dict.fromkeys(color for color in included if color not in exclusions))
    return ResolvedColors(resolved or None, needs_input=not resolved)


def apply_selections(
    draft: Draft,
    selections: list[ColorSelection],
    available: list[str] | None,
    current: Draft | None,
) -> set[str]:
    slots = {slot.id: slot for slot in draft.slots}
    previous = {slot.id: slot.hard.color for slot in current.slots} if current else {}
    seen, unresolved = set(), set()
    for selection in selections:
        if selection.slot_id not in slots or selection.slot_id in seen:
            raise ValueError("Color selection must name one unique output slot")
        if selection.base == "current" and selection.slot_id not in previous:
            raise ValueError("Cannot edit colors of a nonexistent previous slot")
        seen.add(selection.slot_id)
        resolved = resolve_selection(selection, available, previous.get(selection.slot_id))
        slots[selection.slot_id].hard.color = resolved.colors
        if resolved.needs_input:
            unresolved.add(selection.slot_id)
    for slot in draft.slots:
        old, new = previous.get(slot.id), slot.hard.color
        same = (
            old is None
            and new is None
            or (old is not None and new is not None and set(old) == set(new))
        )
        if slot.id not in seen and not same:
            raise ValueError("Changed colors need an explicit selection")
    return unresolved
