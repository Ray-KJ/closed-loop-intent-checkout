"""Grounding prevents catalog-first/default sizes from becoming user permissions."""

import pytest

from llm_service.size_requirements import SizeInstruction, quoted_sizes, resolve_size


@pytest.mark.parametrize(
    "text",
    [
        "i want to buy a black dress",
        "I'm looking for a dress",
        "a small budget",
        "SGD 30",
        "我想買黑色洋裝",
    ],
)
def test_missing_size_never_becomes_xs_or_any(text):
    assert resolve_size(SizeInstruction(values=[], quote=""), text, None, False) == (None, False)


@pytest.mark.parametrize("values,quote", [(["XS"], ""), (["XS"], "XS"), (["XS"], "black dress")])
def test_an_invented_xs_cannot_be_confirmed(values, quote):
    with pytest.raises(ValueError):
        resolve_size(
            SizeInstruction(values=values, quote=quote), "i want to buy a black dress", None, False
        )


@pytest.mark.parametrize(
    "text,size",
    [
        ("M", "M"),
        ("size m", "M"),
        ("M號", "M"),
        ("medium", "M"),
        ("extra small", "XS"),
        ("特大號", "XL"),
        ("pequeña", "S"),
    ],
)
def test_explicit_user_size_can_be_normalized_from_an_exact_quote(text, size):
    assert resolve_size(SizeInstruction(values=[size], quote=text), text, None, False) == (
        size,
        True,
    )


def test_size_words_do_not_match_letters_inside_words_or_contractions():
    assert quoted_sizes("I'm buying a black dress for SGD 30") == set()
    assert quoted_sizes("特大號") == {"XL"}


@pytest.mark.parametrize("old", ["XS", "M", None])
def test_a_previously_confirmed_size_or_any_survives_an_unrelated_edit(old):
    assert resolve_size(SizeInstruction(values=[], quote=""), "black instead", old, True) == (
        old,
        True,
    )
    assert resolve_size(SizeInstruction(values=[], quote=""), "black instead", old, False) == (
        None,
        False,
    )


@pytest.mark.parametrize("text", ["any size", "no size preference", "不限尺寸", "cualquier talla"])
def test_any_requires_explicit_size_permission(text):
    assert resolve_size(SizeInstruction(values=[], quote=text), text, None, False) == (None, True)


def test_any_color_and_size_alternatives_do_not_grant_any_size():
    assert resolve_size(
        SizeInstruction(values=[], quote="any color"), "any color", None, False
    ) == (None, False)
    assert resolve_size(
        SizeInstruction(values=["S", "M"], quote="S or M"), "S or M", None, False
    ) == (None, False)


@pytest.mark.parametrize("text", ["One", "2", "$15 total", "cotton please", "一件"])
@pytest.mark.parametrize("previous", ["M", None])
def test_non_size_answer_cannot_erase_a_confirmed_size_even_if_model_quotes_it(text, previous):
    assert resolve_size(SizeInstruction(values=[], quote=text), text, previous, True) == (
        previous,
        True,
    )


@pytest.mark.parametrize("text", ["clear my size", "reset size", "清除尺寸", "start fresh"])
def test_explicit_size_or_purchase_reset_still_clears_confirmation(text):
    assert resolve_size(SizeInstruction(values=[], quote=text), text, "M", True) == (None, False)


@pytest.mark.parametrize("text", ["size XXL", "size 12", "尺寸還沒決定", "S or M"])
def test_a_new_unsupported_or_ambiguous_size_does_not_preserve_an_old_m(text):
    assert resolve_size(SizeInstruction(values=[], quote=text), text, "M", True) == (None, False)


@pytest.mark.parametrize("text", ["same size", "keep my size", "尺寸不變"])
def test_an_explicit_unchanged_size_keeps_its_existing_confirmation(text):
    assert resolve_size(SizeInstruction(values=[], quote=text), text, "M", True) == ("M", True)


@pytest.mark.parametrize("text", ["1", "with cat on top", "budget is 50", "加上貓咪圖案"])
@pytest.mark.parametrize("quote", ["", "size m"])
def test_repeating_exactly_a_confirmed_size_on_an_unrelated_turn_does_not_need_new_evidence(
    text, quote
):
    assert resolve_size(SizeInstruction(values=["M"], quote=quote), text, "M", True) == ("M", True)


@pytest.mark.parametrize("old", ["M", None])
def test_a_stale_empty_instruction_quote_only_preserves_existing_permission(old):
    assert resolve_size(SizeInstruction(values=[], quote="size m"), "quantity 1", old, True) == (
        old,
        True,
    )


@pytest.mark.parametrize("previous,confirmed", [("M", False), (None, False), (None, True)])
def test_carry_normalization_cannot_grant_a_new_size_or_confirm_a_prefill(previous, confirmed):
    with pytest.raises(ValueError):
        resolve_size(
            SizeInstruction(values=["M"], quote="size m"), "quantity 1", previous, confirmed
        )


@pytest.mark.parametrize(
    "text", ["size L", "any size", "clear my size", "start fresh", "S or M", "尺寸不限"]
)
def test_a_stale_size_cannot_override_an_explicit_size_edit_or_reset(text):
    with pytest.raises(ValueError):
        resolve_size(SizeInstruction(values=["M"], quote="size m"), text, "M", True)


def test_normalization_cannot_accept_a_changed_size_on_an_unrelated_turn():
    with pytest.raises(ValueError):
        resolve_size(SizeInstruction(values=["XS"], quote=""), "with cat on top", "M", True)
