import copy
import json
from types import SimpleNamespace

import pytest

from llm_service.collection import collect_request
from llm_service.collection_followup import resolve_followup
from llm_service.collection_reply import Reply
from llm_service.schemas import CollectionDraft, CollectRequest


def request(text, *, pending=False, missing_qty=False, total=None):
    return CollectRequest(
        mode="collect",
        raw_request=text,
        current=CollectionDraft.model_validate(
            {
                "slots": [
                    {
                        "id": "slot1",
                        "hard": {
                            "category": "Dress",
                            "color": ["Black"],
                            "size": "M",
                            "qty": None if missing_qty else 1,
                            "max_price": 3000,
                        },
                        "soft": [{"id": "cat", "text": "cat pattern on top"}],
                    }
                ],
                "max_total": total,
            }
        ),
        confirmed_fields=["slot1.hard.category", "slot1.hard.color", "slot1.hard.size"]
        + ([] if missing_qty else ["slot1.hard.qty"])
        + ([] if total is None else ["max_total"]),
        pending_switch=pending,
    )


@pytest.mark.parametrize("text", ["80", "$80", "SGD 80", "80.50", "８０"])
def test_a_bare_amount_answers_only_the_sole_missing_budget(text):
    req = request(text)
    old = copy.deepcopy(req.current)
    draft, fields = resolve_followup(req, req.current, ["budget"])
    assert draft.max_total == (8050 if ".50" in text else 8000)
    assert draft.slots == old.slots
    assert "max_total" in fields
    assert req.current == old


@pytest.mark.parametrize(
    "text", ["80", "one", "80 each", "not 80", "if budget is 80", "0", "999999999999999999999"]
)
def test_ambiguous_or_non_budget_numbers_stay_in_model_extraction(text):
    req = request(text, missing_qty=True)
    assert resolve_followup(req, req.current, ["slot1.hard.qty", "budget"]) is None


@pytest.mark.parametrize(
    "text",
    [
        "keep it like now",
        "i want to keep it like now",
        "Keep the current brief.",
        "keep those requirements",
        "保留目前的條件",
        "維持原本需求不變",
    ],
)
@pytest.mark.parametrize("pending", [False, True])
def test_an_explicit_keep_resolves_scope_without_changing_any_requirement(text, pending):
    req = request(text, pending=pending, total=8000)
    draft, fields = resolve_followup(req, req.current, [])
    assert draft == req.current and fields == req.confirmed_fields


def test_keep_with_explicit_budget_changes_only_the_total():
    req = request("keep it like now, i mean the budget is 80", pending=True)
    draft, fields = resolve_followup(req, req.current, ["budget"])
    assert draft.max_total == 8000 and draft.slots == req.current.slots
    assert "max_total" in fields


@pytest.mark.parametrize("text", ["budget 80", "80"])
def test_budget_alone_cannot_resolve_a_real_pending_purchase_switch(text):
    req = request(text, pending=True)
    assert resolve_followup(req, req.current, ["budget"]) is None


@pytest.mark.parametrize(
    "text", ["do not keep it", "keep it but change to trousers", "start fresh", "maybe keep it?"]
)
def test_negations_edits_and_uncertain_keep_are_not_silently_applied(text):
    req = request(text, pending=True)
    assert resolve_followup(req, req.current, []) is None


def test_the_reported_follow_up_sequence_uses_one_reply_call_per_turn_and_never_reopens_scope():
    req = request("80")
    # Unconfirmed unit-cap prefills are not permission and must not be retained.
    expected = req.current.model_dump()
    expected["slots"][0]["hard"]["max_price"] = None
    expected["max_total"] = 8000

    class Client:
        calls = 0

        def complete_json(self, messages, output, **kwargs):
            self.calls += 1
            assert kwargs["name"] == "collection_reply"
            computed = json.loads(messages[1]["content"])["computed"]
            assert computed["status"] == "ready"
            assert computed["missing_fields"] == []
            assert computed["draft"] == expected
            return SimpleNamespace(
                value=Reply(
                    reply="One black M dress, SGD 80 total, with a cat pattern on top. "
                    "Review and sign; optional details are welcome."
                )
            )

    client = Client()
    for text in ["80", "keep it like now, i mean the budget is 80", "i want to keep it like now"]:
        req = req.model_copy(update={"raw_request": text})
        result = collect_request(req, client)
        assert result.status == "ready" and result.draft.model_dump() == expected
        req = req.model_copy(
            update={"current": result.draft, "confirmed_fields": result.confirmed_fields}
        )
    assert client.calls == 3


def test_keep_resolves_scope_but_does_not_invent_an_unanswered_budget():
    req = request("keep it like now", pending=True)

    class Client:
        def complete_json(self, messages, output, **kwargs):
            computed = json.loads(messages[1]["content"])["computed"]
            assert computed["status"] == "needs_input"
            assert computed["missing_fields"] == ["budget"]
            return SimpleNamespace(value=Reply(reply="What total budget would you like?"))

    result = collect_request(req, Client())
    assert result.draft.max_total is None and result.status == "needs_input"
