"""The live-check command stops on failure; these tests never contact Groq."""

import json

import httpx
import pytest
from pydantic import ValidationError

from llm_service.check_demo_judge import CASES, run_checks


def answer(number):
    _, _, description, constraints = CASES[number - 1]
    return [
        {
            "constraint_id": id,
            "result": result,
            "quote": None if result == "exception" else description,
            "source_field": None if result == "exception" else "detail_desc",
            "model": "synthetic-test-model",
        }
        for id, _, result in constraints
    ]


def test_four_cases_send_only_soft_conditions_and_synthetic_product_text(capsys):
    calls = []

    def handler(request):
        calls.append(request)
        number = len(calls)
        data = json.loads(request.content)
        assert request.url.path == "/judge"
        assert set(data) == {"soft", "product"}
        assert data["soft"] == [{"id": id, "text": text} for id, text, _ in CASES[number - 1][3]]
        assert data["product"]["product_id"] == f"synthetic_judge_{number}"
        assert data["product"]["detail_desc"] == CASES[number - 1][2]
        return httpx.Response(200, json=answer(number))

    with httpx.Client(
        base_url="http://synthetic", transport=httpx.MockTransport(handler)
    ) as client:
        run_checks(client)
    assert len(calls) == 4
    assert capsys.readouterr().out.count("soft checks passed") == 4


def test_selecting_one_scene_makes_one_call():
    calls = []

    def handler(request):
        calls.append(request)
        assert json.loads(request.content)["product"]["product_id"] == "synthetic_judge_3"
        return httpx.Response(200, json=answer(3))

    with httpx.Client(
        base_url="http://synthetic", transport=httpx.MockTransport(handler)
    ) as client:
        run_checks(client, [3])
    assert len(calls) == 1


@pytest.mark.parametrize("status", [429, 503])
def test_command_stops_at_first_http_error_without_retry(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"detail": {"reasons": ["llm_unavailable"]}})

    with httpx.Client(
        base_url="http://synthetic", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(httpx.HTTPStatusError):
            run_checks(client)
    assert len(calls) == 1


@pytest.mark.parametrize("failure", ["wrong_result", "bad_quote", "missing_model", "missing_row"])
def test_command_rejects_bad_judgements_instead_of_printing_success(failure):
    data = answer(1)
    if failure == "wrong_result":
        data[0]["result"] = "exception"
    elif failure == "bad_quote":
        data[0]["quote"] = "not in listing"
    elif failure == "missing_model":
        del data[0]["model"]
    else:
        data = []
    with httpx.Client(
        base_url="http://synthetic",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=data)),
    ) as client:
        with pytest.raises((AssertionError, ValidationError)):
            run_checks(client)
