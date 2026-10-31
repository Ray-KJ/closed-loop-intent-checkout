from types import SimpleNamespace

import pytest

from llm_service.collection_reply import (
    Reply,
    asks_answered_requirement,
    consistent_reply,
    reply_language_hint,
    wrong_reply_language,
)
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


def known_brief(*, missing, reply):
    return CollectionResult(
        draft={
            "slots": [
                {
                    "id": "slot1",
                    "hard": {
                        "category": "Dress",
                        "color": ["Black"],
                        "size": "M",
                        "qty": 1,
                        "max_price": None,
                    },
                    "soft": [],
                }
            ],
            "max_total": None if "budget" in missing else 5000,
        },
        status="needs_input",
        confirmed_fields=[
            "slot1.hard.category",
            "slot1.hard.color",
            "slot1.hard.size",
            "slot1.hard.qty",
        ],
        missing_fields=missing,
        reply=reply,
    )


@pytest.mark.parametrize(
    "missing,reply",
    [
        (["budget"], "What total budget would you like for your size M dress?"),
        (["budget"], "What is your budget for a black dress in size M?"),
        (
            ["slot1.hard.color"],
            "Which color would you like for your size M dress within the SGD 50 budget?",
        ),
        (["slot1.hard.size"], "What size would you like within your SGD 50 budget?"),
    ],
)
def test_context_mentions_are_not_questions_about_already_answered_requirements(missing, reply):
    class Client:
        def complete_json(self, *args, **kwargs):
            pytest.fail("A valid question must not trigger a repair or a false outage")

    result = known_brief(missing=missing, reply=reply)
    assert not asks_answered_requirement(result, reply)
    assert (
        consistent_reply(
            result, CollectRequest(mode="collect", raw_request="with cat on top"), Client()
        )
        == reply
    )


@pytest.mark.parametrize(
    "reply",
    [
        "What size would you like?",
        "Which is your preferred size?",
        "Please confirm your size.",
        "What category, quantity and size do you want?",
        "What is your budget and size?",
    ],
)
def test_actual_requests_for_an_answered_size_still_require_repair(reply):
    assert asks_answered_requirement(known_brief(missing=["budget"], reply=reply), reply)


@pytest.mark.parametrize(
    "reply",
    [
        "What is your total budget?",
        "Please provide your spending limit.",
        "How much would you like to spend?",
        "What size and budget do you want?",
    ],
)
def test_actual_requests_for_an_answered_budget_still_require_repair(reply):
    assert asks_answered_requirement(known_brief(missing=["slot1.hard.size"], reply=reply), reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Do you want to keep the current black dress, size M, quantity 1, "
        "and its requirements, or start fresh?",
        "Keep the current purchase or start a new purchase?",
        "要保留目前條件，還是重新開始？",
    ],
)
def test_a_reply_cannot_reopen_a_resolved_purchase_switch(reply):
    result = known_brief(missing=["budget"], reply=reply)

    class Client:
        def complete_json(self, *args, **kwargs):
            return SimpleNamespace(value=Reply(reply="What total budget would you like?"))

    assert (
        consistent_reply(
            result, CollectRequest(mode="collect", raw_request="keep it like now"), Client()
        )
        == "What total budget would you like?"
    )


def test_a_repair_that_still_asks_keep_or_reset_is_not_published():
    result = known_brief(missing=["budget"], reply="Keep it or start fresh?")

    class Client:
        def complete_json(self, *args, **kwargs):
            return SimpleNamespace(value=Reply(reply="Keep it or start fresh?"))

    with pytest.raises(ProviderUnavailable, match="invalid_response"):
        consistent_reply(
            result, CollectRequest(mode="collect", raw_request="keep it like now"), Client()
        )


def test_an_actual_pending_purchase_switch_still_asks_for_a_decision():
    result = known_brief(
        missing=["purchase_scope"], reply="Keep the previous conditions or start fresh?"
    )
    result.status = "confirm_switch"

    class Client:
        def complete_json(self, *args, **kwargs):
            pytest.fail("A genuine switch question must remain available")

    assert (
        consistent_reply(
            result, CollectRequest(mode="collect", raw_request="a different purchase"), Client()
        )
        == result.reply
    )


@pytest.mark.parametrize(
    "bad_reply",
    [
        "已記錄：1 件黑色連身裙，M 號，總預算 80 元。請確認是否繼續？",
        "One black dress, size M, quantity 1, SGD 80 total. Please confirm whether to continue?",
        "Recorded your choices.",
    ],
)
def test_ready_english_followup_repairs_wrong_language_and_extra_continue_questions(bad_reply):
    import json

    result = known_brief(missing=[], reply=bad_reply)
    result.status = "ready"
    good_reply = (
        "One black M dress, SGD 80 total. Review and sign the authorization; "
        "optional requirements are welcome."
    )

    class Client:
        def complete_json(self, messages, output, **kwargs):
            payload = json.loads(messages[1]["content"])
            assert payload["reply_language"] == "English"
            assert "previous_reply_language_example" not in payload
            assert payload["computed"]["status"] == "ready"
            assert payload["computed"]["missing_fields"] == []
            return SimpleNamespace(value=Reply(reply=good_reply))

    assert (
        consistent_reply(
            result, CollectRequest(mode="collect", raw_request="80 dollars, one and m"), Client()
        )
        == good_reply
    )


@pytest.mark.parametrize(
    "bad_reply",
    [
        "已經完成，可以檢查並簽署授權。",
        "Please confirm whether to continue?",
        "All recorded.",
    ],
)
def test_a_repair_that_still_violates_language_or_ready_action_is_not_published(bad_reply):
    result = known_brief(missing=[], reply="請確認是否繼續？")
    result.status = "ready"

    class Client:
        def complete_json(self, *args, **kwargs):
            return SimpleNamespace(value=Reply(reply=bad_reply))

    with pytest.raises(ProviderUnavailable, match="invalid_response"):
        consistent_reply(
            result, CollectRequest(mode="collect", raw_request="80 dollars, one and m"), Client()
        )


@pytest.mark.parametrize(
    "raw,reply",
    [
        (
            "80 dollars, one and m",
            "One black dress, size M, SGD 80 total. "
            "Review and sign to continue the authorization process.",
        ),
        ("一件、M 號、預算 80 元", "已記錄，請檢查並簽署授權，簽署後代理會繼續搜尋。"),
        (
            "Please reply in Traditional Chinese: one black M dress, SGD 80 total.",
            "可以檢查並簽署授權，也歡迎補充其他需求。",
        ),
        (
            "請用英文回答，一件黑色洋裝",
            "Review and sign your authorization. Optional details are welcome.",
        ),
        (
            "One dress with a Chinese print",
            "One dress with a Chinese print. Review and sign your authorization.",
        ),
    ],
)
def test_correct_language_and_actual_signing_instructions_do_not_spend_a_repair_call(raw, reply):
    result = known_brief(missing=[], reply=reply)
    result.status = "ready"

    class Client:
        def complete_json(self, *args, **kwargs):
            pytest.fail("A valid reply should not require another model call")

    assert (
        consistent_reply(result, CollectRequest(mode="collect", raw_request=raw), Client()) == reply
    )


def test_language_guard_does_not_treat_a_quoted_chinese_feature_as_chinese_conversation():
    assert reply_language_hint("80 dollars, one and m") == "English"
    assert not wrong_reply_language(
        "English", "One dress with the text 可愛貓咪. Review and sign the authorization."
    )
    assert reply_language_hint("Please reply in French: one dress") is None
    assert reply_language_hint("黒いドレスを一枚ください") is None
