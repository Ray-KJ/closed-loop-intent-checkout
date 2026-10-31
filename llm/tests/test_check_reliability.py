"""The live conversation checker retains context and stops instead of replaying turns."""

import pytest

from llm_service import check_reliability
from llm_service.provider import ProviderUnavailable
from llm_service.schemas import CollectionResult
from llm_service.settings import GroqSettings


def test_conversation_checker_stops_on_an_unrecovered_error_and_preserves_context(monkeypatch):
    calls = []

    class Client:
        longest_retry_after = None

        def __init__(self, settings):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    first = CollectionResult.model_validate(
        {
            "draft": {
                "slots": [
                    {
                        "id": "slot1",
                        "hard": {
                            "category": None,
                            "color": None,
                            "size": None,
                            "qty": None,
                            "max_price": None,
                        },
                        "soft": [],
                    }
                ],
                "max_total": None,
            },
            "status": "needs_input",
            "confirmed_fields": [],
            "missing_fields": ["slot1.hard.category"],
            "reply": "Do you mean a T-shirt?",
        }
    )

    def collect(request, client):
        calls.append(request)
        if len(calls) == 1:
            assert request.current is None
            return first
        assert request.current == first.draft
        assert request.confirmed_fields == first.confirmed_fields
        raise ProviderUnavailable("rate_limited", 429)

    monkeypatch.setattr(check_reliability, "GroqClient", Client)
    monkeypatch.setattr(check_reliability, "collect_request", collect)
    with pytest.raises(ProviderUnavailable, match="rate_limited"):
        check_reliability.conversation(GroqSettings())
    assert [request.raw_request for request in calls] == check_reliability.CONVERSATION[:2]
