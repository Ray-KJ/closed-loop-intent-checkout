from types import SimpleNamespace

import pytest

from llm_service.collection_reply import Reply, consistent_reply
from llm_service.provider import ProviderUnavailable
from llm_service.schemas import CollectionDraft, CollectionResult, CollectRequest


def pending(reply):
    return CollectionResult(
        draft={"slots": [], "max_total": None},
        status="needs_input",
        confirmed_fields=[],
        missing_fields=["category", "budget"],
        reply=reply,
    )


@pytest.mark.parametrize(
    "reply",
    [
        "Please review and sign the authorization.",
        "可以簽署授權了。",
        "Listo para firmar.",
    ],
)
def test_a_still_unsafe_repair_fails_closed_instead_of_publishing_a_signing_invitation(reply):
    class Client:
        def complete_json(self, messages, output, **kwargs):
            assert kwargs["name"] == "collection_reply"
            assert "needs_input" in messages[1]["content"]
            return SimpleNamespace(value=Reply(reply=reply))

    with pytest.raises(ProviderUnavailable, match="invalid_response"):
        consistent_reply(
            pending(reply), CollectRequest(mode="collect", raw_request="clothes"), Client()
        )


def test_reply_repair_keeps_user_language_and_uses_the_computed_missing_fields():
    class Client:
        def complete_json(self, messages, output, **kwargs):
            assert "我想買衣服" in messages[1]["content"]
            assert '"missing_fields": ["category", "budget"]' in messages[1]["content"]
            return SimpleNamespace(value=Reply(reply="想買哪類衣服？預算是多少？"))

    reply = consistent_reply(
        pending("可以簽署了。"), CollectRequest(mode="collect", raw_request="我想買衣服"), Client()
    )
    assert reply == "想買哪類衣服？預算是多少？"


def test_an_already_consistent_reply_spends_no_second_model_call():
    class Client:
        def complete_json(self, *args, **kwargs):
            pytest.fail("Consistent reply must not spend more quota")

    assert (
        consistent_reply(
            pending("What clothing category and budget?"),
            CollectRequest(mode="collect", raw_request="clothes"),
            Client(),
        )
        == "What clothing category and budget?"
    )


@pytest.mark.parametrize(
    "question",
    [
        "What category, quantity and size do you want?",
        "What is your per-item budget?",
    ],
)
def test_budget_reply_cannot_ask_for_a_size_or_extra_cap_already_decided(question):
    result = pending(question)
    result.draft = CollectionDraft.model_validate(
        {
            "slots": [
                {
                    "id": "slot1",
                    "hard": {
                        "category": None,
                        "color": ["Black"],
                        "size": "L",
                        "qty": None,
                        "max_price": None,
                    },
                    "soft": [],
                }
            ],
            "max_total": 5000,
        }
    )
    result.confirmed_fields = ["slot1.hard.color", "slot1.hard.size", "max_total"]
    result.missing_fields = ["slot1.hard.category", "slot1.hard.qty"]

    class Client:
        def complete_json(self, *args, **kwargs):
            return SimpleNamespace(value=Reply(reply="Which category and quantity would you like?"))

    assert (
        consistent_reply(result, CollectRequest(mode="collect", raw_request="budget 50"), Client())
        == "Which category and quantity would you like?"
    )
