"""Large Core histories stay small without changing signed facts or source evidence."""

import copy
import json

import pytest
from test_agent import app_client, history, payload, product, search

from llm_service.agent import AgentRequest, agent_step
from llm_service.agent_context import compact_request
from llm_service.check_agent import case_request


def test_repeated_listing_text_is_sent_once_and_extra_metadata_is_not_sent():
    data = payload()
    listing = product()
    listing["detail_desc"] = "cotton " * 1000 + "wash instructions at the end"
    listing["image_url"] = "/images/huge-metadata-not-needed.jpg"
    data["history"] = [history(results=[listing]) for _ in range(10)]
    original = copy.deepcopy(data)
    context = compact_request(AgentRequest.model_validate(data))
    assert data == original
    encoded = json.dumps(context)
    assert len(encoded) < len(json.dumps(data)) / 4
    assert len(context["products"]) == 1
    assert context["products"][0]["variants"] == listing["variants"]
    assert "wash instructions at the end" in encoded
    assert "listing excerpt; not complete" in encoded
    assert "huge-metadata-not-needed" not in encoded
    assert len(context["history"]) == 10


def test_rejected_results_and_disallowed_or_over_budget_variants_cannot_enter_shortlist():
    data = payload()
    forged = product()
    forged.update(product_id="forged", seller_id="wrong")
    expensive = product()
    expensive.update(product_id="expensive")
    expensive["variants"][0].update(variant_id="too_much", price=2600)
    data["history"] = [
        history(results=[forged], rejections=[{"code": "invalid_filters", "field": "color"}]),
        history(results=[forged, expensive, product()]),
    ]
    context = compact_request(AgentRequest.model_validate(data))
    assert [entry["product_id"] for entry in context["products"]] == ["synthetic_joggers"]
    assert context["history"][0]["result_product_ids"] == []
    assert context["history"][0]["rejections"] == [{"code": "invalid_filters", "field": "color"}]
    assert context["max_total"] == 5000
    assert context["slots"][0]["hard"]["max_price"] == 3000
    assert context["omitted_product_count"] == 0


def test_shortlist_capacity_counts_only_eligible_deduplicated_products():
    data = payload()
    candidates = []
    for number in range(15):
        item = product()
        item.update(product_id=f"eligible_{number:02}")
        item["variants"][0].update(variant_id=f"variant_{number:02}", price=2000 + number)
        candidates.append(item)
    wrong_seller, too_expensive = product(), product()
    wrong_seller.update(product_id="wrong_seller", seller_id="not_allowed")
    too_expensive.update(product_id="too_expensive")
    too_expensive["variants"][0]["price"] = 2600
    data["history"] = [history(results=[*candidates, wrong_seller, too_expensive])] * 2
    context = compact_request(AgentRequest.model_validate(data))
    assert len(context["products"]) == 12
    assert context["omitted_product_count"] == 3
    assert all(item["product_id"].startswith("eligible_") for item in context["products"])


def test_only_ineligible_results_do_not_imply_hidden_candidates():
    data = payload()
    item = product()
    item["seller_id"] = "not_allowed"
    data["history"] = [history(results=[item])]
    context = compact_request(AgentRequest.model_validate(data))
    assert context["products"] == []
    assert context["omitted_product_count"] == 0


def test_known_pick_case_has_a_complete_cart_and_correct_cent_arithmetic():
    context = compact_request(AgentRequest.model_validate(case_request("pick")))
    assert context["omitted_product_count"] == 0
    assert context["known_cart_feasibility"] == {
        "complete": True,
        "lowest_total_cents": 4800,
        "unit_limits_cents": {"slot1": 2500},
    }
    assert [product["product_id"] for product in context["products"]] == ["synthetic_var_allowed_M"]


def test_common_seller_and_combined_total_are_required_before_claiming_a_complete_cart():
    data = case_request("multi")
    context = compact_request(AgentRequest.model_validate(data))
    assert context["known_cart_feasibility"]["complete"] is True
    assert context["known_cart_feasibility"]["lowest_total_cents"] == 1900
    data["history"][0]["results"][3]["variants"][0]["price"] = 1300
    context = compact_request(AgentRequest.model_validate(data))
    assert context["known_cart_feasibility"]["complete"] is False
    assert context["known_cart_feasibility"]["lowest_total_cents"] == 2100


def test_incomplete_same_seller_cart_cannot_be_completed_using_another_store():
    data = case_request("multi")
    data["history"][0]["results"] = data["history"][0]["results"][1:]
    data["history"][0]["results"][0]["seller_id"] = "seller_a"
    context = compact_request(AgentRequest.model_validate(data))
    assert context["known_cart_feasibility"]["complete"] is False
    assert context["known_cart_feasibility"]["lowest_total_cents"] is None


def test_no_history_has_no_complete_cart():
    context = compact_request(AgentRequest.model_validate(payload()))
    assert context["products"] == []
    assert context["known_cart_feasibility"]["complete"] is False


def test_exhausted_bounded_searches_never_loosen_budget_or_invent_a_pick():
    data = payload()
    other = search()
    other["filters"]["color"] = "Black"
    data["history"] = [history(results=[]), history(proposal=other, results=[])]
    with app_client(lambda request: pytest.fail("Exhausted search spent quota")) as client:
        response = client.post("/agent/step", json=data)
    assert response.status_code == 200
    assert response.json()["kind"] == "search"
    assert response.json()["filters"] == search()["filters"]
    assert "no-match" in response.json()["rationale"]


def test_exhaustion_does_not_hide_provider_outages_when_a_candidate_exists():
    data = payload()
    data["history"] = [history()]
    from llm_service.provider import ProviderUnavailable

    class Broken:
        def complete_json(self, *args, **kwargs):
            raise ProviderUnavailable("rate_limited", 429)

    with pytest.raises(ProviderUnavailable, match="rate_limited"):
        agent_step(AgentRequest.model_validate(data), Broken())


def test_latest_listing_facts_replace_older_prices_without_losing_new_variants():
    data = payload()
    older = product()
    older["variants"][0]["price"] = 1000
    older["variants"].append(
        {"variant_id": "var_black_M", "color": "Black", "size": "M", "price": 2200}
    )
    data["history"] = [history(results=[older]), history()]
    context = compact_request(AgentRequest.model_validate(data))
    assert context["products"][0]["variants"][0]["price"] == 2400
    assert {variant["variant_id"] for variant in context["products"][0]["variants"]} == {
        "var_known_M",
        "var_black_M",
    }
