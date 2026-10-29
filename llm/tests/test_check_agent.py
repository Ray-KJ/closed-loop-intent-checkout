"""Offline checks of the explicit live agent checker, including unsafe pick detection."""

import json

import httpx
import pytest

from llm_service.check_agent import case_request, run_checks, search


def pick(variant="var_allowed_M", qty=2):
    return {
        "kind": "pick",
        "items": [{"slot": "slot1", "variant_id": variant, "qty": qty}],
        "rationale": "Known matching variant from the permitted seller.",
    }


def test_default_cases_send_exact_synthetic_contract_and_validate_both_action_kinds(capsys):
    names = iter(("search", "pick", "recover", "empty"))
    calls = []

    def handler(request):
        name = next(names)
        calls.append(request)
        assert request.url.path == "/agent/step"
        assert json.loads(request.content) == case_request(name)
        return httpx.Response(200, json=pick() if name == "pick" else search())

    with httpx.Client(
        base_url="http://synthetic", transport=httpx.MockTransport(handler)
    ) as client:
        run_checks(client)
    assert len(calls) == 4
    assert capsys.readouterr().out.count("proposal checks passed") == 4


def test_multi_slot_case_enforces_whole_cart_one_seller_and_combined_budget():
    proposal = {
        "kind": "pick",
        "rationale": "Both items from seller B within the total cap.",
        "items": [
            {"slot": "slot1", "variant_id": "var_slot1_seller_b", "qty": 1},
            {"slot": "slot2", "variant_id": "var_slot2_seller_b", "qty": 1},
        ],
    }
    with httpx.Client(
        base_url="http://synthetic",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=proposal),
        ),
    ) as client:
        run_checks(client, ["multi"])


@pytest.mark.parametrize("failure", ["other_seller", "unseen", "quantity", "duplicate_slot"])
def test_checker_refuses_unsafe_picks_even_when_shape_is_valid(failure):
    proposal = pick()
    if failure == "other_seller":
        proposal = pick("var_wrong_seller_M")
    elif failure == "unseen":
        proposal = pick("not_in_history")
    elif failure == "quantity":
        proposal = pick(qty=3)
    else:
        proposal["items"] *= 2
    with httpx.Client(
        base_url="http://synthetic",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=proposal),
        ),
    ) as client:
        with pytest.raises(AssertionError):
            run_checks(client, ["pick"])


@pytest.mark.parametrize("failure", ["mixed", "over_budget"])
def test_checker_refuses_multi_slot_mixed_seller_or_excess_total(failure):
    seller = "seller_a" if failure == "mixed" else "seller_b"
    proposal = {
        "kind": "pick",
        "rationale": "Test",
        "items": [
            {"slot": "slot1", "variant_id": f"var_slot1_{seller}", "qty": 1},
            {"slot": "slot2", "variant_id": "var_slot2_seller_a", "qty": 1},
        ],
    }
    # Both answers are invalid; the checker can detect the unit cap before the
    # final cart checks. A separate same-seller total-only failure is below.
    if failure == "mixed":
        proposal["items"][1]["variant_id"] = "var_slot2_seller_b"
    with httpx.Client(
        base_url="http://synthetic",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=proposal),
        ),
    ) as client:
        with pytest.raises(AssertionError):
            run_checks(client, ["multi"])


def test_total_budget_guard_uses_quantity_not_just_unit_price():
    from llm_service.agent import PickProposal
    from llm_service.check_agent import check_pick

    data = case_request("pick")
    data["history"][0]["results"][1]["variants"][0]["price"] = 2600
    # Unit 2600 is allowed by 3000, but quantity 2 exceeds total 5000.
    with pytest.raises(AssertionError, match="total_cap"):
        check_pick(PickProposal.model_validate(pick()), data)


@pytest.mark.parametrize("status", [429, 503])
def test_checker_stops_on_first_error_without_retry(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status)

    with httpx.Client(
        base_url="http://synthetic", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(httpx.HTTPStatusError):
            run_checks(client)
    assert len(calls) == 1
