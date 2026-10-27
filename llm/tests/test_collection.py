"""Proposed conversation interface: no defaults count as user-confirmed permissions."""

import copy
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from llm_service.app import create_app
from llm_service.provider import GroqClient
from llm_service.settings import GroqSettings

# Intentionally restricted synthetic vocabulary; production options come from Core.
FIXTURE_OPTIONS = {
    "categories": ["Trousers", "T-shirt", "Dress"],
    "colors": ["Black", "White", "Dark Blue"],
    "sizes": ["XS", "S", "M", "L", "XL"],
}


def draft():
    return {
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


def all_fields():
    return [
        f"slot1.hard.{field}"
        for field in (
            "category",
            "color",
            "size",
            "qty",
            "max_price",
        )
    ] + ["max_total"]


def answer(**changes):
    return {
        "action": "continue",
        "draft": draft(),
        "confirmed_fields": all_fields(),
        "reply": "Your purchase requirements are ready for review.",
        **changes,
    }


def client_for(data, inspect=None):
    if "color_selections" not in data:
        slots = data.get("draft", data).get("slots", [])
        data = {
            **data,
            "color_selections": [
                {
                    "slot_id": slot["id"],
                    "base": "any" if slot["hard"]["color"] is None else "selection",
                    "groups": [],
                    "colors": slot["hard"]["color"] or [],
                    "exclude_groups": [],
                    "exclude_colors": [],
                }
                for slot in slots
            ],
        }

    def handler(request):
        if inspect:
            inspect(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(data)},
                    }
                ],
            },
        )

    return TestClient(
        create_app(
            GroqSettings(api_key="test-key"),
            provider_factory=lambda settings: GroqClient(
                settings, transport=httpx.MockTransport(handler)
            ),
        )
    )


def post(client, **changes):
    return client.post(
        "/parse",
        json={
            "mode": "collect",
            "raw_request": "navy joggers, size M",
            "catalog_options": FIXTURE_OPTIONS,
            **changes,
        },
    )


def test_opt_in_response_is_separate_from_a_formal_mandate_and_ready_is_computed():
    with client_for(answer()) as client:
        result = post(client).json()
    assert result["status"] == "ready" and result["missing_fields"] == []
    assert "draft" in result and "slots" not in result
    assert "signature" not in result and "order_id" not in result


def test_missing_quantity_is_null_and_unconfirmed_prefills_are_cleared():
    data = answer(
        confirmed_fields=["slot1.hard.category", "slot1.hard.color", "slot1.hard.size"],
        reply="How many would you like, and what is your budget?",
    )

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        hard = envelope["current"]["slots"][0]["hard"]
        assert hard["qty"] is None and hard["max_price"] is None
        assert envelope["current"]["max_total"] is None
        assert envelope["catalog_options"] == FIXTURE_OPTIONS

    # A legacy frontend's 1 / $60 must not become evidence the user answered.
    current = draft()
    current["slots"][0]["hard"]["qty"] = 1
    current["max_total"] = 6000
    with client_for(data, inspect) as client:
        response = post(client, current=current, confirmed_fields=data["confirmed_fields"])
    assert response.status_code == 200
    result = response.json()
    assert result["draft"]["slots"][0]["hard"]["qty"] is None
    assert result["draft"]["slots"][0]["hard"]["max_price"] is None
    assert result["draft"]["max_total"] is None
    assert result["missing_fields"] == ["slot1.hard.qty", "budget"]
    assert result["status"] == "needs_input"


def test_unanswered_null_and_explicit_any_are_distinct():
    data = answer()
    data["draft"]["slots"][0]["hard"].update(color=None, size=None)
    with client_for(data) as client:
        assert post(client).json()["status"] == "ready"
    data["confirmed_fields"] = [
        field
        for field in all_fields()
        if field
        not in (
            "slot1.hard.color",
            "slot1.hard.size",
        )
    ]
    with client_for(data) as client:
        result = post(client).json()
    assert result["missing_fields"] == ["slot1.hard.color", "slot1.hard.size"]
    assert result["status"] == "needs_input"


def test_unresolved_size_alternatives_block_review_until_one_size_is_confirmed():
    data = answer(reply="This purchase supports one size. Should I use M or L?")
    data["draft"]["slots"][0]["hard"]["size"] = None
    data["confirmed_fields"].remove("slot1.hard.size")
    with client_for(data) as client:
        unresolved = post(client, raw_request="size M or L").json()
    assert unresolved["status"] == "needs_input"
    assert unresolved["missing_fields"] == ["slot1.hard.size"]
    assert unresolved["draft"]["slots"][0]["hard"]["size"] is None
    with client_for(answer()) as client:
        chosen = post(
            client,
            raw_request="Use M",
            current=unresolved["draft"],
            confirmed_fields=unresolved["confirmed_fields"],
        ).json()
    assert chosen["status"] == "ready"
    assert chosen["draft"]["slots"][0]["hard"]["size"] == "M"


@pytest.mark.parametrize("unit,total", [(2500, None), (None, 4500), (2500, 4500)])
def test_either_explicit_spending_ceiling_is_sufficient(unit, total):
    data = answer()
    data["draft"]["slots"][0]["hard"]["max_price"] = unit
    data["draft"]["max_total"] = total
    with client_for(data) as client:
        result = post(client).json()
    assert result["status"] == "ready"
    assert result["draft"]["max_total"] == total
    assert result["draft"]["slots"][0]["hard"]["max_price"] == unit


def test_even_explicit_unlimited_budget_cannot_make_a_ready_purchase():
    data = answer()
    data["draft"]["slots"][0]["hard"]["max_price"] = None
    data["draft"]["max_total"] = None
    with client_for(data) as client:
        result = post(client).json()
    assert result["status"] == "needs_input" and result["missing_fields"] == ["budget"]


@pytest.mark.parametrize(
    "field,value,path",
    [
        ("color", ["Gold"], "slot1.hard.color"),
        ("size", "XL", "slot1.hard.size"),
        ("category", "Dress", "slot1.hard.category"),
    ],
)
def test_readiness_checks_supplied_vocabulary_not_hallucinated_stock(field, value, path):
    data = answer()
    data["draft"]["slots"][0]["hard"][field] = value
    options = copy.deepcopy(FIXTURE_OPTIONS)
    options.update(categories=["Trousers"], sizes=["M"])
    with client_for(data) as client:
        result = post(client, catalog_options=options).json()
    assert result["status"] == "needs_input" and path in result["missing_fields"]


def test_supplied_shades_are_forwarded_and_preserved_without_a_three_color_allowlist():
    shades = ["Light Blue", "Dark Green", "Off White", "Grey", "Other Blue", "Purple"]
    options = {**FIXTURE_OPTIONS, "colors": FIXTURE_OPTIONS["colors"] + shades}
    data = answer()
    data["draft"]["slots"][0]["hard"]["color"] = shades

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["catalog_options"] == options

    with client_for(data, inspect) as client:
        result = post(client, catalog_options=options).json()
    assert result["status"] == "ready"
    assert result["draft"]["slots"][0]["hard"]["color"] == shades


def test_literal_other_is_a_specific_catalog_color_not_permission_for_any_color():
    data = answer()
    data["draft"]["slots"][0]["hard"]["color"] = ["Other"]
    with client_for(data) as client:
        result = post(client, catalog_options={**FIXTURE_OPTIONS, "colors": ["Other"]}).json()
    assert result["status"] == "ready"
    assert result["draft"]["slots"][0]["hard"]["color"] == ["Other"]


def test_unknown_requested_color_stays_unresolved_even_with_a_wider_vocabulary():
    data = answer(reply="Gold is unavailable. Which available color would you prefer?")
    data["draft"]["slots"][0]["hard"]["color"] = ["Gold"]
    options = {**FIXTURE_OPTIONS, "colors": ["Yellow", "Light Blue", "Purple", "Other"]}
    with client_for(data) as client:
        result = post(client, catalog_options=options).json()
    assert result["status"] == "needs_input"
    assert result["missing_fields"] == ["slot1.hard.color"]
    assert result["draft"]["slots"][0]["hard"]["color"] == ["Gold"]


@pytest.mark.parametrize("collect", [False, True])
def test_both_modes_resolve_groups_in_code_and_keep_public_shape_and_budgets(collect):
    data = (
        answer() if collect else {**draft(), "reply": "Black and Dark Blue. Review this selection."}
    )
    source = data["draft"] if collect else data
    source["slots"][0]["hard"]["color"] = None  # model's provisional field cannot grant ANY
    data["color_selections"] = [
        {
            "slot_id": "slot1",
            "base": "selection",
            "groups": ["dark"],
            "colors": [],
            "exclude_groups": [],
            "exclude_colors": [],
        }
    ]

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["color_policy"]["groups"]["dark"]["colors"] == ["Black", "Dark Blue"]
        assert "淺色" in envelope["color_policy"]["groups"]["light"]["aliases"]

    with client_for(data, inspect) as client:
        request = {
            "raw_request": "two dark T-shirts, M, $25 each, $45 total",
            "catalog_options": FIXTURE_OPTIONS,
        }
        if collect:
            request["mode"] = "collect"
        response = client.post("/parse", json=request)
    assert response.status_code == 200
    result = response.json()
    resolved = result["draft"] if collect else result
    assert resolved["slots"][0]["hard"]["color"] == ["Black", "Dark Blue"]
    assert resolved["slots"][0]["hard"]["max_price"] == 2500
    assert resolved["max_total"] == 4500
    assert "color_selections" not in result


@pytest.mark.parametrize("collect", [False, True])
def test_empty_group_never_returns_a_ready_or_unrestricted_purchase(collect):
    data = answer() if collect else {**draft(), "reply": "Please choose another color."}
    data["color_selections"] = [
        {
            "slot_id": "slot1",
            "base": "selection",
            "groups": ["blue"],
            "colors": [],
            "exclude_groups": [],
            "exclude_colors": [],
        }
    ]
    with client_for(data) as client:
        response = client.post(
            "/parse",
            json={
                "raw_request": "all blues",
                "catalog_options": {**FIXTURE_OPTIONS, "colors": ["White"]},
                **({"mode": "collect"} if collect else {}),
            },
        )
    if collect:
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "needs_input"
        assert "slot1.hard.color" in result["missing_fields"]
        assert "slot1.hard.color" not in result["confirmed_fields"]
    else:
        assert response.status_code == 503


@pytest.mark.parametrize(
    "selections",
    [
        [
            {
                "slot_id": "missing",
                "base": "any",
                "groups": [],
                "colors": [],
                "exclude_groups": [],
                "exclude_colors": [],
            }
        ],
        [
            {
                "slot_id": "slot1",
                "base": "any",
                "groups": [],
                "colors": [],
                "exclude_groups": [],
                "exclude_colors": [],
            }
        ]
        * 2,
        [
            {
                "slot_id": "slot1",
                "base": "selection",
                "groups": [],
                "colors": [" "],
                "exclude_groups": [],
                "exclude_colors": [],
            }
        ],
        [],
    ],
)
def test_invalid_or_missing_color_directives_cannot_bypass_resolution(selections):
    with client_for(answer(color_selections=selections)) as client:
        assert post(client).status_code == 503


def test_a_new_any_color_confirmation_also_needs_an_explicit_selection():
    data = answer(color_selections=[])
    data["draft"]["slots"][0]["hard"]["color"] = None
    with client_for(data) as client:
        assert post(client, raw_request="any color").status_code == 503


def test_unchanged_color_sets_can_be_reordered_without_claiming_an_edit():
    current = draft()
    current["slots"][0]["hard"]["color"] = ["Black", "Dark Blue"]
    data = answer(color_selections=[])
    data["draft"]["slots"][0]["hard"]["color"] = ["Dark Blue", "Black"]
    with client_for(data) as client:
        result = post(
            client, raw_request="keep everything", current=current, confirmed_fields=all_fields()
        ).json()
    assert result["status"] == "ready"
    assert set(result["draft"]["slots"][0]["hard"]["color"]) == {"Black", "Dark Blue"}


def test_color_and_budget_only_request_keeps_pending_slot_and_asks_all_missing_decisions():
    options = {
        **FIXTURE_OPTIONS,
        "colors": ["Black", "Dark Blue", "White", "Off White", "Light Blue", "Light Pink"],
    }
    data = answer(
        confirmed_fields=["slot1.hard.color", "max_total"],
        color_selections=[
            {
                "slot_id": "slot1",
                "base": "selection",
                "groups": ["light"],
                "colors": [],
                "exclude_groups": [],
                "exclude_colors": [],
            }
        ],
        reply=(
            "I suggest White, Off White, Light Blue and Light Pink. "
            "Which clothing type, size and quantity?"
        ),
    )
    data["draft"]["slots"][0]["hard"].update(
        category=None, color=None, size=None, qty=None, max_price=None
    )
    data["draft"]["slots"][0]["soft"] = []
    data["draft"]["max_total"] = 5000
    with client_for(data) as client:
        response = post(
            client,
            raw_request="I want light colors, with a total budget of SGD 50.",
            catalog_options=options,
        )
    assert response.status_code == 200
    result = response.json()
    hard = result["draft"]["slots"][0]["hard"]
    assert result["status"] == "needs_input"
    assert hard["color"] == ["White", "Off White", "Light Blue", "Light Pink"]
    assert hard["category"] is None and hard["size"] is None and hard["qty"] is None
    assert hard["max_price"] is None and result["draft"]["max_total"] == 5000
    assert set(result["missing_fields"]) == {
        "slot1.hard.category",
        "slot1.hard.size",
        "slot1.hard.qty",
    }


def test_in_scope_empty_slots_are_rejected_instead_of_losing_collected_colors():
    with client_for(
        answer(draft={"slots": [], "max_total": 5000}, confirmed_fields=["max_total"])
    ) as client:
        assert post(client, raw_request="light colors, SGD 50 total").status_code == 503


def test_out_of_scope_keeps_previous_draft_and_cannot_be_ready():
    data = answer(
        action="out_of_scope", reply="We support trousers, T-shirts and dresses, not books."
    )
    data["draft"]["slots"][0]["hard"]["category"] = "Dress"
    with client_for(data) as client:
        result = post(
            client, raw_request="I want a book", current=draft(), confirmed_fields=all_fields()
        ).json()
    assert result["status"] == "out_of_scope"
    assert result["draft"] == draft()


def test_fresh_out_of_scope_request_cannot_create_phantom_merchandise():
    with client_for(answer(action="out_of_scope")) as client:
        result = post(client, raw_request="I want a book").json()
    assert result["status"] == "out_of_scope"
    assert result["draft"] == {"slots": [], "max_total": None}


def test_category_switch_waits_for_explicit_decision_and_passes_pending_context():
    data = answer(action="confirm_switch", reply="Keep the old requirements or start fresh?")
    data["draft"]["slots"][0]["hard"]["category"] = "Dress"
    with client_for(data) as client:
        result = post(
            client,
            raw_request="I want to buy a dress",
            current=draft(),
            confirmed_fields=all_fields(),
        ).json()
    assert result["status"] == "confirm_switch"
    assert result["missing_fields"] == ["purchase_scope"]
    assert result["draft"]["max_total"] == 4500

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["pending_switch"] is True

    with client_for(answer(draft=result["draft"]), inspect) as client:
        resolved = post(
            client,
            raw_request="keep those requirements",
            current=result["draft"],
            confirmed_fields=result["confirmed_fields"],
            pending_switch=True,
        ).json()
    assert resolved["status"] == "ready"


def test_invalid_confirmation_paths_are_rejected_instead_of_granting_permissions():
    data = answer(confirmed_fields=all_fields() + ["slot99.hard.qty"])
    with client_for(data) as client:
        assert post(client).status_code == 503
    with client_for(answer()) as client:
        assert (
            post(client, current=draft(), confirmed_fields=["slot99.hard.qty"]).status_code == 422
        )


def test_user_language_and_unicode_are_forwarded_without_english_enum_language_override():
    text = "我想買深藍色長褲，M號"
    data = answer(reply="想買幾件？預算是多少？")

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["raw_request"] == text

    with client_for(data, inspect) as client:
        result = post(client, raw_request=text).json()
    assert result["reply"] == data["reply"]


def test_optional_catalog_vocabulary_also_preserves_the_legacy_response_shape():
    legacy = {**draft(), "reply": "Review your purchase brief."}

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["catalog_options"] == FIXTURE_OPTIONS
        assert "mode" not in envelope

    with client_for(legacy, inspect) as client:
        result = client.post(
            "/parse",
            json={
                "raw_request": "two navy cotton joggers, M, $25 each, $45 total",
                "catalog_options": FIXTURE_OPTIONS,
            },
        )
    assert result.status_code == 200
    assert result.json() == legacy
