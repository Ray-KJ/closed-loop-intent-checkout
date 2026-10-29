"""Internal model colors have one source; public drafts keep list/null colors."""

from pydantic import Field, field_validator

from llm_service.color_groups import ColorInstruction, ColorSelection
from llm_service.schemas import (
    CollectedDraft,
    CollectionDraft,
    Draft,
    Hard,
    ParseResult,
    PositiveInteger,
    Slot,
)
from llm_service.size_requirements import SizeInstruction


class ExtractedHard(Hard):
    color: ColorInstruction | None

    @field_validator("color")
    @classmethod
    def valid_colors(cls, colors: ColorInstruction | None) -> ColorInstruction | None:
        # Override Hard's list validator only inside the provider output schema.
        # ColorInstruction already validates the object; public lists are validated
        # again when converting to the normal draft below.
        return colors


class ExtractedCollectionHard(ExtractedHard):
    qty: PositiveInteger | None
    size: SizeInstruction


class ExtractedSlot(Slot):
    hard: ExtractedHard


class ExtractedCollectionSlot(ExtractedSlot):
    hard: ExtractedCollectionHard


class ExtractedParseResult(ParseResult):
    slots: list[ExtractedSlot] = Field(min_length=1, max_length=3)


class ExtractedCollectionDraft(CollectionDraft):
    slots: list[ExtractedCollectionSlot] = Field(max_length=3)


class ExtractedCollectionResult(CollectedDraft):
    draft: ExtractedCollectionDraft


def extract_colors(draft: Draft, current: Draft | None) -> tuple[dict, list[ColorSelection]]:
    """Bind each instruction to its own slot; null preserves an unchanged color.

    This only reconstructs a provisional draft. Callers must validate its public
    schema and resolve every instruction before returning anything to Core.
    """
    fields = draft.model_dump()
    previous = {slot.id: slot.hard.color for slot in current.slots} if current else {}
    selections = []
    for slot in fields["slots"]:
        instruction = slot["hard"]["color"]
        if instruction is None:
            slot["hard"]["color"] = previous.get(slot["id"])
        else:
            selections.append(ColorSelection(slot_id=slot["id"], **instruction))
            slot["hard"]["color"] = None
    return fields, selections


def extract_collection(
    draft: ExtractedCollectionDraft, current: CollectionDraft | None
) -> tuple[dict, list[ColorSelection]]:
    fields, selections = extract_colors(draft, current)
    for slot in fields["slots"]:
        # Resolved against raw user text by collect_request before publication.
        slot["hard"]["size"] = None
    return fields, selections
