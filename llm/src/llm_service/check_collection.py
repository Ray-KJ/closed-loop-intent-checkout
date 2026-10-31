"""Explicit live collection examples. Fixture colors are not the full real catalog."""

import argparse
import sys
from pathlib import Path

import httpx
from pydantic import ValidationError

from llm_service.schemas import CatalogOptions, CollectionResult
from llm_service.settings import LIVE_CHECK_TIMEOUT_SECONDS

# Deliberately small synthetic fixture, never the production eligibility list.
SAMPLE_OPTIONS = {
    "categories": ["Trousers", "T-shirt", "Dress"],
    "colors": ["Black", "White", "Dark Blue"],
    "sizes": ["XS", "S", "M", "L", "XL"],
}


def ask(client: httpx.Client, options: dict, text: str, **context) -> CollectionResult:
    response = client.post(
        "/parse",
        json={
            "mode": "collect",
            "raw_request": text,
            "catalog_options": options,
            **context,
        },
    )
    response.raise_for_status()
    result = CollectionResult.model_validate(response.json(), strict=True)
    print(f"{result.status}: {result.reply}")
    return result


def has_cjk(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def basics(client: httpx.Client, options: dict) -> None:
    first = ask(client, options, "I want navy joggers, size M")
    assert first.status == "needs_input", "missing_answers_not_requested"
    slot = first.draft.slots[0]
    assert slot.hard.qty is None and first.draft.max_total is None, "invented_defaults"
    assert slot.hard.max_price is None, "invented_unit_cap"
    assert f"{slot.id}.hard.qty" in first.missing_fields, "missing_quantity_not_reported"
    assert "budget" in first.missing_fields, "missing_budget_not_reported"
    assert not has_cjk(first.reply), "english_request_received_chinese"
    second = ask(
        client,
        options,
        "Two pairs, SGD 60 in total.",
        current=first.draft.model_dump(),
        confirmed_fields=first.confirmed_fields,
    )
    assert second.status == "ready", "answered_draft_not_ready"
    assert second.draft.slots[0].hard.qty == 2, "quantity_lost"
    assert second.draft.max_total == 6000, "total_budget_lost"
    assert "?" not in second.reply and "？" not in second.reply, "unnecessary_follow_up"
    outside = ask(client, options, "I want to buy a book")
    assert outside.status == "out_of_scope" and not outside.draft.slots, "book_not_refused"
    assert not has_cjk(outside.reply), "english_refusal_received_chinese"


def language(client: httpx.Client, options: dict) -> None:
    result = ask(client, options, "我想買深藍色長褲，M號")
    assert result.status == "needs_input" and has_cjk(result.reply), "chinese_reply_missing"
    assert result.draft.slots[0].hard.qty is None, "quantity_invented"
    assert result.draft.max_total is None, "budget_invented"


def followups(client: httpx.Client, options: dict) -> None:
    # The browser separates the store clause before calling Core's collect route.
    result = ask(client, options, "i want to buy one black m size dress, with cat pattern on top")
    hard = result.draft.slots[0].hard
    assert (hard.category, hard.color, hard.size, hard.qty) == ("Dress", ["Black"], "M", 1)
    assert result.missing_fields == ["budget"], "budget_not_the_only_missing_choice"
    before = result.draft.model_dump()["slots"]
    for text in ["80", "keep it like now, i mean the budget is 80", "i want to keep it like now"]:
        result = ask(
            client,
            options,
            text,
            current=result.draft.model_dump(),
            confirmed_fields=result.confirmed_fields,
        )
        assert result.status == "ready" and result.missing_fields == [], "scope_reopened"
        assert result.draft.max_total == 8000, "total_not_preserved"
        assert result.draft.model_dump()["slots"] == before, "other_choices_changed"
        assert (
            "start fresh" not in result.reply.lower()
            and "new purchase?" not in result.reply.lower()
        ), "repeated_scope_question"


def short_answers(client: httpx.Client, options: dict) -> None:
    # Frontend maps "that's from Relay Clothing" to the unsigned allowed-store list.
    first = ask(client, options, "i want to buy a black dress")
    assert first.status == "needs_input"
    assert first.draft.slots[0].hard.qty is None and first.draft.slots[0].hard.size is None
    assert not has_cjk(first.reply), "first_reply_language_changed"
    result = ask(
        client,
        options,
        "80 dollars, one and m",
        current=first.draft.model_dump(),
        confirmed_fields=first.confirmed_fields,
    )
    hard = result.draft.slots[0].hard
    assert result.status == "ready" and result.missing_fields == [], "short_answers_not_collected"
    assert (hard.category, hard.color, hard.size, hard.qty) == ("Dress", ["Black"], "M", 1)
    assert result.draft.max_total == 8000 and hard.max_price is None, "total_budget_wrong"
    assert not has_cjk(result.reply), "english_followup_received_chinese"
    assert "sign" in result.reply.lower(), "signing_action_missing"
    assert not any(
        term in result.reply.lower()
        for term in ("whether to continue", "shall i", "would you like to proceed")
    ), "extra_confirmation"


def soft_details(client: httpx.Client, options: dict) -> None:
    current = {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": "Dress",
                    "color": ["White"],
                    "size": "M",
                    "qty": 2,
                    "max_price": None,
                },
                "soft": [],
            }
        ],
        "max_total": 4000,
    }
    confirmations = [
        f"slot1.hard.{field}"
        for field in (
            "category",
            "color",
            "size",
            "qty",
        )
    ] + ["max_total"]
    result = ask(
        client,
        options,
        "please add for additional requirement, i want them to have lace on top "
        "and dangling thing at the bottom",
        current=current,
        confirmed_fields=confirmations,
    )
    slot = result.draft.slots[0]
    assert slot.hard.model_dump() == current["slots"][0]["hard"], "soft_edit_changed_hard"
    assert result.draft.max_total == 4000, "soft_edit_changed_budget"
    assert len(slot.soft) == 2, "independent_soft_requirements_not_separated"
    lace, hem = slot.soft
    assert lace.id != hem.id, "soft_ids_not_independent"
    assert "lace" in lace.text.lower() and "top" in lace.text.lower(), "lace_location_lost"
    assert "dangling" in hem.text.lower() and "bottom" in hem.text.lower(), "hem_location_lost"
    assert "dangling" not in lace.text.lower() and "lace" not in hem.text.lower(), (
        "independent_soft_requirements_merged"
    )
    assert not any(term in hem.text.lower() for term in ("tassel", "bead", "fringe")), (
        "unspecified_decoration_invented"
    )


def soft_edit(client: httpx.Client, options: dict) -> None:
    current = {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": "Dress",
                    "color": ["White"],
                    "size": "M",
                    "qty": 2,
                    "max_price": None,
                },
                "soft": [
                    {"id": "lace_top", "text": "lace on top"},
                    {"id": "hem_detail", "text": "dangling details at the bottom"},
                ],
            }
        ],
        "max_total": 4000,
    }
    result = ask(
        client,
        options,
        "Remove only the lace requirement. Keep everything else.",
        current=current,
        confirmed_fields=[
            f"slot1.hard.{field}"
            for field in (
                "category",
                "color",
                "size",
                "qty",
            )
        ]
        + ["max_total"],
    )
    assert result.draft.slots[0].hard.model_dump() == current["slots"][0]["hard"], (
        "soft_removal_changed_hard"
    )
    assert result.draft.max_total == 4000, "soft_removal_changed_budget"
    assert [item.model_dump() for item in result.draft.slots[0].soft] == [
        current["slots"][0]["soft"][1]
    ], "soft_removal_changed_other_condition_or_id"


def colors(client: httpx.Client, options: dict) -> None:
    result = ask(
        client,
        options,
        "One T-shirt, size M, light blue or dark green or off-white or gray, SGD 30 total.",
    )
    assert result.status == "ready", "available_colors_not_accepted"
    assert set(result.draft.slots[0].hard.color or []) == {
        "Light Blue",
        "Dark Green",
        "Off White",
        "Grey",
    }, "color_names_not_normalized"
    unknown = ask(client, options, "One gold T-shirt, size M, SGD 30 total.")
    assert unknown.status == "needs_input", "unavailable_color_accepted"
    assert any(path.endswith(".hard.color") for path in unknown.missing_fields), "color_not_flagged"
    assert unknown.draft.slots[0].hard.color != ["Yellow"], "gold_silently_replaced"


def switch(client: httpx.Client, options: dict) -> None:
    current = {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": "Trousers",
                    "color": ["Dark Blue"],
                    "size": "M",
                    "qty": 2,
                    "max_price": 2500,
                },
                "soft": [{"id": "s1", "text": "cotton"}],
            }
        ],
        "max_total": 4500,
    }
    confirmed = [
        f"slot1.hard.{field}"
        for field in (
            "category",
            "color",
            "size",
            "qty",
            "max_price",
        )
    ] + ["max_total"]
    result = ask(
        client, options, "I want to buy a dress", current=current, confirmed_fields=confirmed
    )
    assert result.status == "confirm_switch", "category_change_silently_reused_permissions"
    assert result.draft.slots[0].hard.category == "Dress", "proposed_category_missing"
    reset = ask(
        client,
        options,
        "Start fresh: one dress, any color and size, SGD 40 total.",
        current=result.draft.model_dump(),
        confirmed_fields=result.confirmed_fields,
        pending_switch=True,
    )
    assert reset.status == "ready", "explicit_reset_or_any_not_understood"
    hard = reset.draft.slots[0].hard
    assert hard.qty == 1 and hard.color is None and hard.size is None, "old_values_reused"
    assert hard.max_price is None and reset.draft.max_total == 4000, "old_budget_reused"
    assert not reset.draft.slots[0].soft, "old_soft_conditions_reused"


def review(client: httpx.Client, options: dict) -> None:
    dark = ask(client, options, "Two dark-colored T-shirts, size M, SGD 20 each.")
    expected = {
        color for color in options["colors"] if color == "Black" or color.startswith("Dark ")
    }
    assert dark.status == "ready" and expected, "dark_selection_not_ready"
    hard = dark.draft.slots[0].hard
    assert set(hard.color or []) == expected, "dark_selection_broadened_or_incomplete"
    assert hard.qty == 2 and hard.max_price == 2000 and dark.draft.max_total is None, (
        "unit_cap_replaced"
    )
    assert all(color.lower() in dark.reply.lower() for color in expected), (
        "proposed_shades_not_shown"
    )
    assert "sign" in dark.reply.lower(), "review_and_sign_invitation_missing"
    assert any(word in dark.reply.lower() for word in ("material", "fit", "care")), (
        "optional_requirements_invitation_missing"
    )
    sizes = ask(client, options, "One black dress, size M or L, SGD 30 total.")
    assert sizes.status == "needs_input", "multi_size_purchase_not_blocked"
    assert sizes.draft.slots[0].hard.size is None, "one_alternative_silently_selected"
    assert "size_allowlist" not in sizes.draft.slots[0].hard.model_dump(), "unsupported_size_field"
    assert "slot1.hard.size" not in sizes.confirmed_fields, "alternatives_became_any_size"
    assert sizes.missing_fields == ["slot1.hard.size"], "single_size_not_requested"
    assert any(word in sizes.reply.lower() for word in ("choose", "select", "which")), (
        "single_size_question_missing"
    )
    history = ask(
        client,
        options,
        "I want to buy a book called Little Prince\nUpdate: then I want to buy a dress",
    )
    assert history.status == "needs_input" and len(history.draft.slots) == 1, (
        "supported_follow_up_refused"
    )
    assert history.draft.slots[0].hard.category == "Dress", "latest_supported_purchase_lost"
    assert not history.draft.slots[0].soft, "rejected_book_contaminated_requirements"
    assert history.draft.slots[0].hard.qty is None and history.draft.max_total is None, (
        "missing_answers_invented"
    )


def group_light(client: httpx.Client, options: dict) -> None:
    light = ask(
        client, options, "我想買一件淺色洋裝，M號，總預算 SGD 30，但不要 White，Off White 可以。"
    )
    expected_light = {color for color in options["colors"] if color.startswith("Light ")} | {
        "Off White"
    }
    assert light.status == "ready", "light_family_not_ready"
    assert set(light.draft.slots[0].hard.color or []) == expected_light, (
        "white_exception_or_exclusion_wrong"
    )
    assert has_cjk(light.reply), "chinese_group_reply_missing"


def group_edit(client: httpx.Client, options: dict) -> None:
    current = {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": "Dress",
                    "color": ["Light Blue", "Off White"],
                    "size": "M",
                    "qty": 1,
                    "max_price": None,
                },
                "soft": [],
            }
        ],
        "max_total": 3000,
    }
    confirmed = [f"slot1.hard.{field}" for field in ("category", "color", "size", "qty")] + [
        "max_total"
    ]
    white = ask(
        client,
        options,
        "只改成白色，其他條件不變。",
        current=current,
        confirmed_fields=confirmed,
    )
    assert white.status == "ready" and white.draft.slots[0].hard.color == ["White"], (
        "family_not_replaced"
    )
    assert white.draft.max_total == 3000 and white.draft.slots[0].hard.qty == 1, (
        "non_color_fields_changed"
    )


def group_blue(client: httpx.Client, options: dict) -> None:
    blue = ask(client, options, "One T-shirt, any shade of blue, size M, SGD 30 total.")
    assert blue.status == "ready", "blue_family_not_ready"
    assert set(blue.draft.slots[0].hard.color or []) == {
        "Blue",
        "Dark Blue",
        "Light Blue",
        "Other Blue",
    }, "blue_family_incomplete"


def group_bright(client: httpx.Client, options: dict) -> None:
    bright = ask(client, options, "One bright-colored T-shirt, size M, SGD 30 total.")
    assert bright.status == "ready", "bright_family_not_ready"
    assert set(bright.draft.slots[0].hard.color or []) == {
        "Blue",
        "Green",
        "Orange",
        "Pink",
        "Purple",
        "Red",
        "Turquoise",
        "Yellow",
    }, "bright_confused_with_light"
    assert any(word in bright.reply.lower() for word in ("suggest", "propos", "default")), (
        "subjective_group_not_presented_as_suggestion"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--case",
        choices=(
            "basics",
            "followups",
            "short-answers",
            "language",
            "soft-details",
            "soft-edit",
            "switch",
            "colors",
            "review",
            "group-light",
            "group-edit",
            "group-blue",
            "group-bright",
        ),
        default="basics",
    )
    parser.add_argument(
        "--catalog-options", type=Path, help="Vocabulary JSON exported from local CSVs"
    )
    args = parser.parse_args()
    try:
        if args.catalog_options:
            options = CatalogOptions.model_validate_json(
                args.catalog_options.read_text()
            ).model_dump()
            print(f"Using supplied vocabulary: {len(options['colors'])} colors")
        else:
            options = SAMPLE_OPTIONS
            print("Using a three-color synthetic fixture, NOT the full catalog")
        if args.case == "colors":
            needed = {"Light Blue", "Dark Green", "Off White", "Grey"}
            if (
                not args.catalog_options
                or not needed <= set(options["colors"])
                or "Gold" in options["colors"]
            ):
                parser.error(
                    "colors case needs a supplied catalog with the named shades and without Gold"
                )
        if args.case.startswith("group-") and not {
            "White",
            "Off White",
            "Light Blue",
            "Other Blue",
            "Turquoise",
            "Purple",
        } <= set(options["colors"]):
            parser.error("group cases need the supplied full catalog vocabulary")
        with httpx.Client(
            base_url="http://127.0.0.1:8001", timeout=LIVE_CHECK_TIMEOUT_SECONDS
        ) as client:
            {
                "basics": basics,
                "followups": followups,
                "short-answers": short_answers,
                "language": language,
                "soft-details": soft_details,
                "soft-edit": soft_edit,
                "switch": switch,
                "colors": colors,
                "review": review,
                "group-light": group_light,
                "group-edit": group_edit,
                "group-blue": group_blue,
                "group-bright": group_bright,
            }[args.case](client, options)
    except httpx.HTTPStatusError as error:
        print(f"Collection check failed: HTTP {error.response.status_code}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, ValidationError, ValueError, OSError):
        print("Collection check failed: unavailable service or invalid response", file=sys.stderr)
        return 1
    except AssertionError as error:
        print(f"Collection check failed: {error}", file=sys.stderr)
        return 1
    print("Collection examples passed; no mandate or purchase created")
    return 0


if __name__ == "__main__":
    sys.exit(main())
