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


def client_for(data, inspect=None, *, model_output=False):
    data = copy.deepcopy(data)
    if not model_output:
        # Public-shaped scenario fixtures are converted to the internal model's
        # single color field. Policy cases supply explicit instructions below.
        selections = data.pop("color_selections", None)
        for slot in data.get("draft", data).get("slots", []):
            colors = slot["hard"]["color"]
            if selections is not None:
                selection = next(
                    (item for item in selections if item["slot_id"] == slot["id"]), None
                )
                slot["hard"]["color"] = (
                    {key: value for key, value in selection.items() if key != "slot_id"}
                    if selection is not None
                    else None
                )
            elif (
                colors is not None
                or f"{slot['id']}.hard.color" in data.get("confirmed_fields", [])
                or "action" not in data
            ):
                slot["hard"]["color"] = {
                    "base": "any" if colors is None else "selection",
                    "groups": [],
                    "colors": colors or [],
                    "exclude_groups": [],
                    "exclude_colors": [],
                }

    def handler(request):
        body = json.loads(request.content)
        if body["response_format"]["json_schema"]["name"] == "collection_reply":
            repair = json.loads(body["messages"][1]["content"])
            state = repair["computed"]
            chinese = (repair.get("reply_language") or "").startswith("Chinese")
            reply = (
                (
                    "條件齊全，可以檢查並簽署授權，也歡迎補充其他需求。"
                    if state["status"] == "ready"
                    else "請補充尚未回答的條件。"
                )
                if chinese
                else (
                    "Your brief is ready to review and sign. Optional requirements are welcome."
                    if state["status"] == "ready"
                    else "Which missing choices would you like?"
                )
            )
            return httpx.Response(
                200,
                json={
                    "model": "test-model",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": json.dumps({"reply": reply})},
                        }
                    ],
                },
            )
        if inspect:
            inspect(body)
        generated = copy.deepcopy(data)
        envelope = json.loads(body["messages"][1]["content"])
        previous = {slot["id"]: slot for slot in (envelope.get("current") or {}).get("slots", [])}
        for slot in generated.get("draft", {}).get("slots", []):
            value = slot["hard"]["size"]
            if isinstance(value, dict):
                continue
            path = f"{slot['id']}.hard.size"
            old = previous.get(slot["id"])
            preserved = (
                old and path in envelope["confirmed_fields"] and old["hard"]["size"] == value
            )
            if preserved and path in generated.get("confirmed_fields", []):
                instruction = {"values": [], "quote": ""}
            elif value is None and path not in generated.get("confirmed_fields", []) and not old:
                instruction = {"values": [], "quote": ""}
            else:
                instruction = {
                    "values": []
                    if value is None
                    else value
                    if isinstance(value, list)
                    else [value],
                    "quote": envelope["raw_request"],
                }
            slot["hard"]["size"] = instruction
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(generated)},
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


@pytest.mark.parametrize("collect", [False, True])
def test_independent_soft_conditions_keep_their_ids_when_only_one_is_removed(collect):
    current = draft()
    current["slots"][0]["soft"] = [
        {"id": "lace_top", "text": "lace on top"},
        {"id": "hem_detail", "text": "dangling details at the bottom"},
    ]
    first = answer() if collect else {**draft(), "reply": "Recorded both details."}
    source = first["draft"] if collect else first
    source["slots"][0]["soft"] = copy.deepcopy(current["slots"][0]["soft"])
    request = {"raw_request": "lace on top and dangling thing at the bottom"}
    if collect:
        request["mode"] = "collect"
        request["current"] = current
        request["confirmed_fields"] = all_fields()
    with client_for(first) as client:
        response = client.post("/parse", json=request)
    assert response.status_code == 200
    result = response.json()["draft"] if collect else response.json()
    assert result["slots"][0]["soft"] == current["slots"][0]["soft"]

    second = copy.deepcopy(first)
    (second["draft"] if collect else second)["slots"][0]["soft"] = [current["slots"][0]["soft"][1]]

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["current"]["slots"][0]["soft"] == current["slots"][0]["soft"]

    request.update(raw_request="Remove only the lace requirement", current=current)
    if collect:
        request["confirmed_fields"] = all_fields()
    with client_for(second, inspect) as client:
        response = client.post("/parse", json=request)
    assert response.status_code == 200
    result = response.json()["draft"] if collect else response.json()
    assert result["slots"][0]["soft"] == [
        {"id": "hem_detail", "text": "dangling details at the bottom"}
    ]
    assert result["slots"][0]["hard"] == current["slots"][0]["hard"]
    assert result["max_total"] == current["max_total"]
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
        assert post(client, raw_request="any color and any size").json()["status"] == "ready"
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


def test_size_alternatives_require_one_size_and_preserve_other_confirmed_choices():
    data = answer(reply="Please choose one size: M or L.")
    data["draft"]["slots"][0]["hard"]["size"] = ["M", "L"]
    with client_for(data) as client:
        unresolved = post(
            client, raw_request="size M or L", current=draft(), confirmed_fields=all_fields()
        ).json()
    assert unresolved["status"] == "needs_input"
    assert unresolved["missing_fields"] == ["slot1.hard.size"]
    assert unresolved["draft"]["slots"][0]["hard"]["size"] is None
    assert "size_allowlist" not in unresolved["draft"]["slots"][0]["hard"]
    assert "slot1.hard.size" not in unresolved["confirmed_fields"]
    expected = draft()
    expected["slots"][0]["hard"]["size"] = None
    assert unresolved["draft"] == expected
    data["draft"]["max_total"] = 5000
    data["draft"]["slots"][0]["hard"]["size"] = None
    data["confirmed_fields"].remove("slot1.hard.size")

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["current"]["slots"][0]["hard"]["size"] is None
        assert "size_allowlist" not in envelope["current"]["slots"][0]["hard"]
        assert "slot1.hard.size" not in envelope["confirmed_fields"]

    with client_for(data, inspect) as client:
        edited = post(
            client,
            raw_request="SGD 50 total",
            current=unresolved["draft"],
            confirmed_fields=unresolved["confirmed_fields"],
        ).json()
    assert edited["draft"]["max_total"] == 5000
    assert edited["draft"]["slots"][0]["hard"]["size"] is None
    assert edited["missing_fields"] == ["slot1.hard.size"]
    with client_for(answer()) as client:
        chosen = post(
            client,
            raw_request="Use M",
            current=unresolved["draft"],
            confirmed_fields=unresolved["confirmed_fields"],
        ).json()
    assert chosen["status"] == "ready"
    assert chosen["draft"]["slots"][0]["hard"]["size"] == "M"
    assert "size_allowlist" not in chosen["draft"]["slots"][0]["hard"]


@pytest.mark.parametrize("any_size", [False, True])
def test_pending_size_can_be_resolved_by_one_size_or_explicit_any(any_size):
    current = draft()
    current["slots"][0]["hard"]["size"] = None
    data = answer()
    if any_size:
        data["draft"]["slots"][0]["hard"]["size"] = None
    with client_for(data) as client:
        response = post(
            client,
            raw_request="any size" if any_size else "M",
            current=current,
            confirmed_fields=[p for p in all_fields() if p != "slot1.hard.size"],
        )
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "ready"
    assert "slot1.hard.size" in result["confirmed_fields"]
    assert result["draft"]["slots"][0]["hard"]["size"] == (None if any_size else "M")


@pytest.mark.parametrize("extra", ["draft", "confirmation"])
def test_deferred_size_allowlist_is_rejected_before_provider_call(extra):
    current = draft()
    confirmed = all_fields()
    if extra == "draft":
        current["slots"][0]["hard"].update(size=None, size_allowlist=["S", "M"])
    else:
        confirmed.append("slot1.hard.size_allowlist")
    with client_for(
        answer(), lambda body: pytest.fail("Unsupported request reached model")
    ) as client:
        assert post(client, current=current, confirmed_fields=confirmed).status_code == 422


@pytest.mark.parametrize("sizes", [["XXL"], [True], "S or M"])
def test_invalid_model_size_alternatives_are_not_treated_as_any(sizes):
    data = answer()
    data["draft"]["slots"][0]["hard"]["size"] = sizes
    with client_for(data) as client:
        assert post(client, raw_request="S or M").status_code == 503


def test_formal_parse_cannot_accept_a_chat_only_size_allowlist():
    current = draft()
    current["slots"][0]["hard"].update(size=None, size_allowlist=["S", "M"])
    with client_for(answer()) as client:
        response = client.post(
            "/parse", json={"raw_request": "keep my choices", "current": current}
        )
    assert response.status_code == 422


def black_dress_answer(
    size_instruction, *, reply="What size, quantity and total budget would you like?"
):
    data = answer(reply=reply)
    data["draft"]["slots"][0].update(soft=[])
    data["draft"]["slots"][0]["hard"].update(
        category="Dress",
        color=["Black"],
        size=size_instruction,
        qty=None,
        max_price=None,
    )
    data["draft"]["max_total"] = None
    data["confirmed_fields"] = ["slot1.hard.category", "slot1.hard.color"]
    return data


@pytest.mark.parametrize(
    "instruction",
    [
        {"values": ["XS"], "quote": ""},
        {"values": ["XS"], "quote": "XS"},
        {"values": ["XS"], "quote": "black dress"},
    ],
)
def test_a_black_dress_request_cannot_acquire_a_model_invented_xs(instruction):
    data = black_dress_answer(instruction, reply="I noted a black dress in XS.")
    data["confirmed_fields"].append("slot1.hard.size")
    with client_for(data) as client:
        response = post(client, raw_request="i want to buy a black dress")
    assert response.status_code == 503
    assert response.json() == {"detail": {"reasons": ["llm_unavailable"]}}
    assert "XS" not in response.text


@pytest.mark.parametrize("text", ["quantity 1", "with cat on top"])
def test_repeated_confirmed_size_with_old_evidence_does_not_break_a_follow_up(text):
    current = draft()
    data = answer(reply="Your changes are recorded.")
    data["draft"]["slots"][0]["hard"]["size"] = {"values": ["M"], "quote": "size m"}
    data["draft"]["slots"][0]["hard"]["color"] = None
    if text == "quantity 1":
        data["draft"]["slots"][0]["hard"]["qty"] = 1
    else:
        data["draft"]["slots"][0]["soft"].append({"id": "pattern", "text": "cat on top"})
    with client_for(data, model_output=True) as client:
        response = post(client, raw_request=text, current=current, confirmed_fields=all_fields())
    assert response.status_code == 200
    value = response.json()
    hard = value["draft"]["slots"][0]["hard"]
    assert hard == {**current["slots"][0]["hard"], "qty": 1 if text == "quantity 1" else 2}
    assert "slot1.hard.size" in value["confirmed_fields"]
    assert value["draft"]["max_total"] == current["max_total"]
    assert value["draft"]["slots"][0]["soft"] == data["draft"]["slots"][0]["soft"]


def test_invalid_size_logs_only_a_safe_stage_without_changing_the_public_error(caplog):
    data = black_dress_answer({"values": ["XS"], "quote": ""})
    with client_for(data) as client:
        response = post(client, raw_request="black dress with PRIVATE_PATTERN")
    assert response.status_code == 503
    assert response.json() == {"detail": {"reasons": ["llm_unavailable"]}}
    assert "stage=collection_size" in caplog.text
    assert "PRIVATE_PATTERN" not in caplog.text


def test_an_unprovided_size_stays_pending_even_if_the_model_adds_an_any_confirmation():
    data = black_dress_answer({"values": [], "quote": ""})
    data["confirmed_fields"].append("slot1.hard.size")
    with client_for(data) as client:
        response = post(client, raw_request="i want to buy a black dress")
    assert response.status_code == 200
    result = response.json()
    assert result["draft"]["slots"][0]["hard"]["size"] is None
    assert "slot1.hard.size" not in result["confirmed_fields"]
    assert result["missing_fields"] == ["slot1.hard.size", "slot1.hard.qty", "budget"]
    assert result["status"] == "needs_input"
    assert "What size" in result["reply"]


def test_an_unconfirmed_product_size_is_not_carried_into_a_new_user_request():
    current = draft()
    current["slots"][0]["hard"]["size"] = "XS"
    data = black_dress_answer({"values": [], "quote": ""})

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["current"]["slots"][0]["hard"]["size"] is None

    with client_for(data, inspect) as client:
        response = post(
            client, raw_request="i want to buy a black dress", current=current, confirmed_fields=[]
        )
    assert response.status_code == 200
    assert response.json()["draft"]["slots"][0]["hard"]["size"] is None
    assert "slot1.hard.size" not in response.json()["confirmed_fields"]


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
        result = post(
            client,
            catalog_options=options,
            **({"raw_request": "size XL"} if field == "size" else {}),
        ).json()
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
                **(
                    {"mode": "collect", "current": draft(), "confirmed_fields": all_fields()}
                    if collect
                    else {}
                ),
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
    "instruction",
    [
        ["Dark Blue"],  # the internal schema no longer has a redundant color array
        {
            "base": "selection",
            "groups": [],
            "colors": [" "],
            "exclude_groups": [],
            "exclude_colors": [],
        },
        {
            "base": "any",
            "groups": ["blue"],
            "colors": [],
            "exclude_groups": [],
            "exclude_colors": [],
        },
        {
            "base": "selection",
            "groups": ["invented"],
            "colors": [],
            "exclude_groups": [],
            "exclude_colors": [],
        },
        {
            "slot_id": "another-slot",
            "base": "any",
            "groups": [],
            "colors": [],
            "exclude_groups": [],
            "exclude_colors": [],
        },
        None,  # a new confirmation cannot turn an absent instruction into ANY
    ],
)
def test_invalid_or_missing_color_instructions_cannot_bypass_resolution(instruction):
    data = answer()
    data["draft"]["slots"][0]["hard"]["color"] = instruction
    with client_for(data, model_output=True) as client:
        assert post(client).status_code == 503


@pytest.mark.parametrize("collect", [False, True])
def test_navy_needs_only_one_color_instruction_and_keeps_both_price_caps(collect):
    data = answer() if collect else {**draft(), "reply": "Review your navy joggers."}
    source = data["draft"] if collect else data
    source["slots"][0]["hard"]["color"] = {
        "base": "selection",
        "groups": [],
        "colors": ["Dark Blue"],
        "exclude_groups": [],
        "exclude_colors": [],
    }
    # This is the actual provider shape: no fixture conversion or second directive.
    with client_for(data, model_output=True) as client:
        request = {"raw_request": "two navy cotton joggers, size M, $25 each, $45 total"}
        if collect:
            request["mode"] = "collect"
        response = client.post("/parse", json=request)
    assert response.status_code == 200
    result = response.json()["draft"] if collect else response.json()
    assert result["slots"][0]["hard"] == draft()["slots"][0]["hard"]
    assert result["max_total"] == 4500
    assert "color_selections" not in response.json()


def test_missing_color_field_in_provider_output_is_not_treated_as_any():
    data = answer()
    del data["draft"]["slots"][0]["hard"]["color"]
    with client_for(data, model_output=True) as client:
        assert post(client).status_code == 503


@pytest.mark.parametrize("collect", [False, True])
def test_null_internal_color_keeps_the_existing_selection_instead_of_granting_any(collect):
    current = draft()
    current["slots"][0]["hard"]["color"] = ["Black", "Dark Blue"]
    data = answer() if collect else {**draft(), "reply": "Kept your existing colors."}
    source = data["draft"] if collect else data
    source["slots"][0]["hard"]["color"] = None
    request = {"raw_request": "keep everything", "current": current}
    if collect:
        request.update(mode="collect", confirmed_fields=all_fields())
    with client_for(data, model_output=True) as client:
        response = client.post("/parse", json=request)
    assert response.status_code == 200
    result = response.json()["draft"] if collect else response.json()
    assert result["slots"][0]["hard"]["color"] == ["Black", "Dark Blue"]
    assert result["max_total"] == current["max_total"]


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
    data = answer(reply="我已記下你的需求，可以檢查並簽署授權，也歡迎補充其他需求。")

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["raw_request"] == text

    with client_for(data, inspect) as client:
        result = post(client, raw_request=text).json()
    assert result["reply"] == data["reply"]


@pytest.mark.parametrize("size", ["M", None])
def test_quantity_only_followup_preserves_confirmed_size_and_other_choices(size):
    current = draft()
    current["slots"][0]["hard"].update(category="T-shirt", color=["Black"], qty=None, size=size)
    confirmed = [path for path in all_fields() if path != "slot1.hard.qty"]
    data = answer(draft=copy.deepcopy(current))
    data["draft"]["slots"][0]["hard"].update(qty=1, size={"values": [], "quote": "One"})
    data["confirmed_fields"].remove("slot1.hard.size")
    with client_for(data) as client:
        result = post(client, raw_request="One", current=current, confirmed_fields=confirmed).json()
    assert result["status"] == "ready" and not result["missing_fields"]
    assert result["draft"]["slots"][0]["hard"] == {**current["slots"][0]["hard"], "qty": 1}
    assert result["draft"]["slots"][0]["soft"] == current["slots"][0]["soft"]
    assert result["draft"]["max_total"] == 4500
    assert "slot1.hard.size" in result["confirmed_fields"]


def test_premature_signing_reply_is_repaired_using_computed_missing_fields():
    data = black_dress_answer(
        {"values": [], "quote": ""}, reply="Please review and sign the authorization."
    )
    with client_for(data) as client:
        response = post(client, raw_request="a black dress")
    assert response.status_code == 200
    assert response.json()["status"] == "needs_input"
    assert "sign" not in response.json()["reply"]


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


def test_resolved_color_operation_keeps_colors_when_model_omits_redundant_confirmation():
    data = answer(
        confirmed_fields=["max_total"],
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
    )
    data["draft"]["slots"][0]["hard"].update(
        category=None, color=["White"], size=None, qty=None, max_price=None
    )
    with client_for(data) as client:
        result = post(
            client, current=draft(), confirmed_fields=[], raw_request="light colors, SGD 45 total"
        ).json()
    assert result["draft"]["slots"][0]["hard"]["color"] == ["White"]
    assert "slot1.hard.color" in result["confirmed_fields"]
    assert set(result["missing_fields"]) == {
        "slot1.hard.category",
        "slot1.hard.size",
        "slot1.hard.qty",
    }


def test_editing_an_unanswered_color_cannot_treat_it_as_previously_confirmed_any():
    data = answer(
        color_selections=[
            {
                "slot_id": "slot1",
                "base": "current",
                "groups": [],
                "colors": ["White"],
                "exclude_groups": [],
                "exclude_colors": [],
            }
        ]
    )
    with client_for(data) as client:
        assert post(client, current=draft(), confirmed_fields=[]).status_code == 503


def test_answering_the_first_category_completes_existing_color_budget_draft():
    current = draft()
    current["slots"][0]["hard"].update(
        category=None, color=["White"], size=None, qty=None, max_price=None
    )
    current["slots"][0]["soft"] = []
    current["max_total"] = 5000
    data = answer(color_selections=[])
    data["draft"]["slots"][0]["hard"].update(
        category="Dress", color=["White"], size="M", qty=1, max_price=None
    )
    data["draft"]["slots"][0]["soft"] = []
    data["draft"]["max_total"] = 5000

    def inspect(body):
        envelope = json.loads(body["messages"][1]["content"])
        assert envelope["has_established_category"] is False
        assert envelope["current"]["slots"][0]["hard"]["color"] == ["White"]

    with client_for(data, inspect) as client:
        response = post(
            client,
            raw_request="One dress, size M.",
            current=current,
            confirmed_fields=["slot1.hard.color", "max_total"],
        )
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["draft"] == data["draft"]


def test_a_placeholder_category_cannot_trigger_a_purchase_switch_question():
    current = draft()
    current["slots"][0]["hard"]["category"] = None
    with client_for(answer(action="confirm_switch")) as client:
        response = post(
            client,
            raw_request="one dress",
            current=current,
            confirmed_fields=["slot1.hard.color", "max_total"],
        )
    assert response.status_code == 503
