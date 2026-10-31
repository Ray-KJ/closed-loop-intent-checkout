"""C34 chat drafts; no inferred defaults become confirmed permissions. C35 is deferred."""

import json

from pydantic import model_validator

from llm_service.collection_budget import apply_total_edit
from llm_service.collection_followup import resolve_followup
from llm_service.collection_prompt import INSTRUCTIONS
from llm_service.collection_reply import consistent_reply, reply_language_hint
from llm_service.color_groups import (
    COLOR_INSTRUCTIONS,
    apply_selections,
    prompt_policy,
)
from llm_service.extraction import ExtractedCollectionResult, extract_collection
from llm_service.provider import GroqClient, ProviderUnavailable
from llm_service.schemas import (
    CollectionDraft,
    CollectionResult,
    CollectRequest,
    confirmation_paths,
)
from llm_service.size_requirements import SIZE_INSTRUCTIONS, resolve_size
from llm_service.soft_requirements import SOFT_INSTRUCTIONS

PROMPT_VERSION = "collect-v13"
SYSTEM_PROMPT = INSTRUCTIONS
SYSTEM_PROMPT += SOFT_INSTRUCTIONS + COLOR_INSTRUCTIONS + SIZE_INSTRUCTIONS


class ColorCollectedDraft(ExtractedCollectionResult):
    @model_validator(mode="after")
    def pending_slot_required(self):
        if self.action != "out_of_scope" and not self.draft.slots:
            raise ValueError("In-scope collection needs a pending slot even without a category")
        return self


def _confirmed_draft(draft: CollectionDraft, confirmed: list[str]) -> CollectionDraft:
    """Do not carry legacy prefill values as answers, or present model defaults as answers."""
    result = draft.model_copy(deep=True)
    for slot in result.slots:
        for field in ("category", "color", "size", "qty", "max_price"):
            if f"{slot.id}.hard.{field}" not in confirmed:
                setattr(slot.hard, field, None)
    if "max_total" not in confirmed:
        result.max_total = None
    return result


def _missing(draft: CollectionDraft, confirmed: list[str], request: CollectRequest) -> list[str]:
    missing = []
    options = request.catalog_options
    if not draft.slots:
        missing.append("category")
    for slot in draft.slots:
        for field in ("category", "color", "size", "qty"):
            path = f"{slot.id}.hard.{field}"
            value = getattr(slot.hard, field)
            required_value = field in ("category", "qty")
            valid = path in confirmed and (value is not None or not required_value)
            if options and value is not None:
                if field == "category":
                    valid = valid and value in options.categories
                elif field == "color":
                    valid = valid and all(color in options.colors for color in value)
                elif field == "size":
                    valid = valid and value in options.sizes
            if not valid:
                missing.append(path)
    # Same spending-ceiling rule as a formal mandate, without writing a mandate.
    bounded = draft.max_total is not None or (
        bool(draft.slots) and all(slot.hard.max_price is not None for slot in draft.slots)
    )
    if not bounded:
        missing.append("budget")
    return missing


def collect_request(request: CollectRequest, client: GroqClient) -> CollectionResult:
    current = (
        _confirmed_draft(request.current, request.confirmed_fields)
        if request.current is not None
        else None
    )
    followup = (
        resolve_followup(request, current, _missing(current, request.confirmed_fields, request))
        if current
        else None
    )
    if followup:
        draft, confirmed = followup
        missing = _missing(draft, confirmed, request)
        result = CollectionResult(
            draft=draft,
            status="needs_input" if missing else "ready",
            confirmed_fields=confirmed,
            missing_fields=missing,
            reply="",
        )
        # One reply-only call, without re-extracting explicit keep/total-only edits.
        result.reply = consistent_reply(result, request, client, corrected_budget=True)
        return result
    envelope = request.model_dump(exclude={"mode"})
    envelope["current"] = current.model_dump() if current is not None else None
    established_category = bool(
        current and any(slot.hard.category is not None for slot in current.slots)
    )
    envelope["has_established_category"] = established_category
    envelope["reply_language"] = reply_language_hint(request.raw_request)
    if request.catalog_options is not None:
        envelope["color_policy"] = prompt_policy(request.catalog_options.colors)
    answer = client.complete_json(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(envelope, ensure_ascii=False, separators=(",", ":")),
            },
        ],
        ColorCollectedDraft,
        name="requirement_collection",
        max_tokens=2048,
    ).value
    if answer.action == "out_of_scope":
        # A refusal must not replace an old draft with invented unsupported merchandise.
        draft = current or CollectionDraft(slots=[], max_total=None)
        confirmed = request.confirmed_fields if current is not None else []
        return CollectionResult(
            draft=draft,
            status="out_of_scope",
            confirmed_fields=confirmed,
            missing_fields=[],
            reply=answer.reply,
        )
    if answer.action == "confirm_switch" and not established_category:
        raise ProviderUnavailable("invalid_response", stage="collection_switch")
    if not set(answer.confirmed_fields) <= confirmation_paths(answer.draft):
        raise ProviderUnavailable("invalid_response", stage="collection_confirmations")
    confirmed = list(dict.fromkeys(answer.confirmed_fields))
    fields, selections = extract_collection(answer.draft, current)
    draft = CollectionDraft.model_validate(fields)
    previous_slots = {slot.id: slot for slot in current.slots} if current else {}
    restored_size = False
    for slot, extracted in zip(draft.slots, answer.draft.slots, strict=True):
        path = f"{slot.id}.hard.size"
        old = previous_slots.get(slot.id)
        try:
            slot.hard.size, size_confirmed = resolve_size(
                extracted.hard.size,
                request.raw_request,
                old.hard.size if old else None,
                old is not None and path in request.confirmed_fields,
            )
        except ValueError:
            raise ProviderUnavailable("invalid_response", stage="collection_size") from None
        confirmed = [item for item in confirmed if item != path]
        if size_confirmed:
            confirmed.append(path)
            restored_size |= path not in answer.confirmed_fields
    edited_colors = {selection.slot_id for selection in selections}
    for selection in selections:
        if (
            selection.base == "current"
            and f"{selection.slot_id}.hard.color" not in request.confirmed_fields
        ):
            raise ProviderUnavailable("invalid_response", stage="collection_current_color")
    for slot in draft.slots:
        path = f"{slot.id}.hard.color"
        if (
            path in confirmed
            and path not in request.confirmed_fields
            and slot.id not in edited_colors
        ):
            raise ProviderUnavailable("invalid_response", stage="collection_color_confirmation")
    try:
        unresolved = apply_selections(
            draft,
            selections,
            request.catalog_options.colors if request.catalog_options is not None else None,
            current,
        )
    except ValueError:
        raise ProviderUnavailable("invalid_response", stage="collection_colors") from None
    # The structured color operation is authoritative for this one field. Models
    # sometimes resolve a requested family but omit the redundant confirmation
    # path; do not then erase the successfully resolved selection as unanswered.
    for selection in selections:
        path = f"{selection.slot_id}.hard.color"
        if selection.slot_id in unresolved:
            if path in confirmed:
                confirmed.remove(path)
        elif path not in confirmed:
            confirmed.append(path)
    draft = _confirmed_draft(draft, confirmed)
    try:
        draft, confirmed, corrected_budget = apply_total_edit(
            draft,
            current,
            confirmed,
            request.raw_request,
            previous_confirmed=request.confirmed_fields,
        )
    except ValueError:
        raise ProviderUnavailable("invalid_response", stage="collection_budget") from None
    missing = _missing(draft, confirmed, request)
    status = "needs_input" if missing else "ready"
    if answer.action == "confirm_switch":
        status, missing = "confirm_switch", ["purchase_scope"]
    result = CollectionResult(
        draft=draft,
        status=status,
        confirmed_fields=confirmed,
        missing_fields=missing,
        reply=answer.reply,
    )
    result.reply = consistent_reply(
        result, request, client, restored_size=restored_size, corrected_budget=corrected_budget
    )
    return result
