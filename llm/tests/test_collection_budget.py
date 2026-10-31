import pytest

from llm_service.collection_budget import apply_total_edit
from llm_service.schemas import CollectionDraft


def draft(unit=None, total=None):
    return CollectionDraft.model_validate(
        {
            "slots": [
                {
                    "id": "slot1",
                    "hard": {
                        "category": "T-shirt",
                        "color": ["Black"],
                        "size": "L",
                        "qty": None,
                        "max_price": unit,
                    },
                    "soft": [{"id": "pattern", "text": "cat pattern"}],
                }
            ],
            "max_total": total,
        }
    )


@pytest.mark.parametrize("text", ["The budget is SGD 50", "my budget: $50", "總預算是50元"])
@pytest.mark.parametrize("old_cap", [None, 2000])
def test_a_total_budget_edit_cannot_become_an_invented_unit_cap(text, old_cap):
    old = draft(unit=old_cap)
    extracted = draft(unit=5000)
    result, confirmed, changed = apply_total_edit(
        extracted,
        old,
        ["slot1.hard.size", "slot1.hard.max_price"],
        text,
        previous_confirmed=["slot1.hard.size"] + (["slot1.hard.max_price"] if old_cap else []),
    )
    assert result.max_total == 5000 and result.slots[0].hard.max_price == old_cap
    assert result.slots[0].hard.qty is None and result.slots[0].hard.size == "L"
    assert result.slots[0].soft == old.slots[0].soft
    assert "max_total" in confirmed and changed
    assert ("slot1.hard.max_price" in confirmed) == (old_cap is not None)


@pytest.mark.parametrize(
    "text",
    [
        "$50 each",
        "budget $50 each",
        "not a budget of $50",
        "budget $50, $20 each",
        "If my budget is $50",
        "no budget",
        "預算50，每件20",
    ],
)
def test_complex_or_non_total_instructions_are_not_reinterpreted_by_the_guard(text):
    value = draft(unit=2000, total=6000)
    assert apply_total_edit(value, value, [], text) == (value, [], False)
