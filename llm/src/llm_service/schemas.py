"""The parse boundary, matching contracts §1 and §5 without importing Core code."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_SAFE_INTEGER = 2**53 - 1
PositiveInteger = Annotated[int, Field(gt=0, le=MAX_SAFE_INTEGER)]
Size = Literal["XS", "S", "M", "L", "XL"]
SizeChoices = Annotated[list[Size], Field(min_length=1, max_length=5)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Soft(StrictModel):
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)

    @field_validator("id", "text")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Soft requirement id and text must not be blank")
        return value


class Hard(StrictModel):
    category: Literal["Trousers", "T-shirt", "Dress"] | None
    color: list[str] | None
    size: Size | None
    max_price: PositiveInteger | None
    qty: PositiveInteger

    @field_validator("color")
    @classmethod
    def valid_colors(cls, colors: list[str] | None) -> list[str] | None:
        if colors is not None and (not colors or any(not color.strip() for color in colors)):
            raise ValueError("Use null for any color, or a non-empty list of color names")
        # Core remains authoritative for the catalog's exact color vocabulary.
        return colors


class Slot(StrictModel):
    id: str = Field(min_length=1)
    hard: Hard
    soft: list[Soft]

    @model_validator(mode="after")
    def valid_ids(self) -> Self:
        if not self.id.strip() or len({item.id for item in self.soft}) != len(self.soft):
            raise ValueError("Slot id must not be blank; soft ids must be unique within a slot")
        return self


class Draft(StrictModel):
    slots: list[Slot] = Field(min_length=1, max_length=3)
    max_total: PositiveInteger | None

    @model_validator(mode="after")
    def unique_slots(self) -> Self:
        if len({slot.id for slot in self.slots}) != len(self.slots):
            raise ValueError("Slot ids must be unique")
        return self


class CatalogOptions(StrictModel):
    categories: list[Literal["Trousers", "T-shirt", "Dress"]] = Field(min_length=1)
    colors: list[str]
    sizes: list[Literal["XS", "S", "M", "L", "XL"]] = Field(min_length=1)

    @field_validator("colors")
    @classmethod
    def nonblank_colors(cls, colors: list[str]) -> list[str]:
        if any(not value.strip() for value in colors):
            raise ValueError("Catalog color names must not be blank")
        return colors


class ParseRequest(StrictModel):
    raw_request: str = Field(min_length=1)
    current: Draft | None = None
    catalog_options: CatalogOptions | None = None

    @field_validator("raw_request")
    @classmethod
    def nonblank_request(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("Describe the purchase or the requested change")
        return text


class ParseResult(Draft):
    # Always emitted for strict generation; Core also accepts null or an omitted reply.
    reply: str | None


# Proposed opt-in collection interface. Nullable quantity exists ONLY in a chat
# draft, never in the legacy parse result or a formal Core mandate.
class CollectionHard(Hard):
    qty: PositiveInteger | None
    # Experimental unsigned collection only. Formal Hard still rejects this key.
    size_allowlist: Annotated[list[Size], Field(min_length=2, max_length=5)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def valid_size_alternatives(self) -> Self:
        if self.size_allowlist is not None:
            if self.size is not None or len(set(self.size_allowlist)) < 2:
                raise ValueError("Use distinct alternative sizes with scalar size null")
            self.size_allowlist = sorted(set(self.size_allowlist))
        return self


class CollectionSlot(Slot):
    hard: CollectionHard


class CollectionDraft(Draft):
    slots: list[CollectionSlot] = Field(max_length=3)


class CollectRequest(ParseRequest):
    mode: Literal["collect"]
    current: CollectionDraft | None = None
    confirmed_fields: list[str] = Field(default_factory=list)
    pending_switch: bool = False

    @model_validator(mode="after")
    def valid_confirmations(self) -> Self:
        allowed = confirmation_paths(self.current)
        if len(set(self.confirmed_fields)) != len(self.confirmed_fields):
            raise ValueError("Confirmed fields must be unique")
        if not set(self.confirmed_fields) <= allowed:
            raise ValueError("Confirmed fields must name existing draft fields")
        return self


def confirmation_paths(draft: CollectionDraft | None) -> set[str]:
    paths = {"max_total"} | {
        f"{slot.id}.hard.{field}"
        for slot in (draft.slots if draft else [])
        for field in ("category", "color", "size", "qty", "max_price")
    }
    return paths | {
        f"{slot.id}.hard.size_allowlist"
        for slot in (draft.slots if draft else [])
        if hasattr(slot.hard, "size_allowlist") or isinstance(slot.hard.size, list)
    }


class CollectedDraft(StrictModel):
    """Model extraction; readiness is computed in code instead of trusted to the model."""

    action: Literal["continue", "out_of_scope", "confirm_switch"]
    draft: CollectionDraft
    confirmed_fields: list[str]
    reply: str = Field(min_length=1)


class CollectionResult(StrictModel):
    draft: CollectionDraft
    status: Literal["ready", "needs_input", "out_of_scope", "confirm_switch"]
    confirmed_fields: list[str]
    missing_fields: list[str]
    reply: str
