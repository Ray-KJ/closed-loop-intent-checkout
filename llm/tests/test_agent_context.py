"""Large Core histories stay small without changing signed facts or source evidence."""

import copy
import json

import pytest
from test_agent import app_client, history, payload, product, search

from llm_service.agent import AgentRequest, agent_step
from llm_service.agent_context import compact_request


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
