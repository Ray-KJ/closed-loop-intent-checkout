"""Policy examples cover every delivered name, without needing private CSVs."""

import pytest

from llm_service.color_groups import (
    ColorSelection,
    color_family,
    expand_group,
    prompt_policy,
    resolve_selection,
)

# Color-name metadata only; no product rows, descriptions or photographs.
CATALOG_COLORS = [
    "Beige",
    "Black",
    "Blue",
    "Dark Beige",
    "Dark Blue",
    "Dark Green",
    "Dark Grey",
    "Dark Orange",
    "Dark Pink",
    "Dark Purple",
    "Dark Red",
    "Dark Turquoise",
    "Dark Yellow",
    "Green",
    "Greenish Khaki",
    "Grey",
    "Greyish Beige",
    "Light Beige",
    "Light Blue",
    "Light Green",
    "Light Grey",
    "Light Orange",
    "Light Pink",
    "Light Purple",
    "Light Red",
    "Light Turquoise",
    "Light Yellow",
    "Off White",
    "Orange",
    "Other",
    "Other Blue",
    "Other Orange",
    "Other Pink",
    "Other Red",
    "Other Yellow",
    "Pink",
    "Purple",
    "Red",
    "Turquoise",
    "White",
    "Yellow",
    "Yellowish Brown",
]


@pytest.mark.parametrize("color", CATALOG_COLORS)
def test_every_delivered_color_has_an_explicit_hue_family(color):
    family = color_family(color)
    assert family is not None
    assert color in expand_group(family, CATALOG_COLORS)


def test_dark_and_light_include_neutrals_and_do_not_overlap():
    dark = expand_group("dark", CATALOG_COLORS)
    light = expand_group("light", CATALOG_COLORS)
    assert dark == ["Black"] + [color for color in CATALOG_COLORS if color.startswith("Dark ")]
    assert set(light) == {"White", "Off White"} | {
        color for color in CATALOG_COLORS if color.startswith("Light ")
    }
    assert set(dark).isdisjoint(light)


def test_all_blues_and_ambiguous_named_exceptions_have_deliberate_membership():
    assert expand_group("blue", CATALOG_COLORS) == ["Blue", "Dark Blue", "Light Blue", "Other Blue"]
    assert color_family("Greyish Beige") == "beige"
    assert color_family("Yellowish Brown") == "brown"
    assert color_family("Greenish Khaki") == "green"
    assert expand_group("white", CATALOG_COLORS) == ["Off White", "White"]
    assert expand_group("other", CATALOG_COLORS) == ["Other"]


@pytest.mark.parametrize(
    "group,expected",
    [
        ("bright", {"Blue", "Green", "Orange", "Pink", "Purple", "Red", "Turquoise", "Yellow"}),
        (
            "pastel",
            {
                "Light Blue",
                "Light Green",
                "Light Orange",
                "Light Pink",
                "Light Purple",
                "Light Red",
                "Light Turquoise",
                "Light Yellow",
            },
        ),
        (
            "earth",
            {
                "Beige",
                "Dark Beige",
                "Light Beige",
                "Greyish Beige",
                "Yellowish Brown",
                "Greenish Khaki",
            },
        ),
        (
            "neutral",
            {
                "Beige",
                "Black",
                "Dark Beige",
                "Dark Grey",
                "Grey",
                "Greyish Beige",
                "Light Beige",
                "Light Grey",
                "Off White",
                "White",
                "Yellowish Brown",
            },
        ),
    ],
)
def test_subjective_groups_are_fixed_reviewable_defaults(group, expected):
    assert set(expand_group(group, CATALOG_COLORS)) == expected


def test_warm_and_cool_are_hue_family_unions_not_lightness_rules():
    assert "Dark Red" in expand_group("warm", CATALOG_COLORS)
    assert "Light Blue" in expand_group("cool", CATALOG_COLORS)
    assert "Black" not in expand_group("cool", CATALOG_COLORS)
    assert "Dark Blue" not in expand_group("warm", CATALOG_COLORS)


def test_groups_intersect_current_options_preserve_spelling_and_drop_duplicates():
    assert expand_group("dark", ["BLACK", "dark blue", "Dark Mauve", "dark blue", "White"]) == [
        "BLACK",
        "dark blue",
        "Dark Mauve",
    ]
    assert expand_group("light", ["Black"]) == []
    assert color_family("Mauve") is None
    assert expand_group("purple", ["Mauve"]) == []


def test_policy_carries_bilingual_aliases_and_marks_subjective_membership():
    policy = prompt_policy(["White", "Off White", "Light Blue", "Blue"])
    assert "淺色" in policy["groups"]["light"]["aliases"]
    assert "all blues" in policy["groups"]["blue"]["aliases"]
    assert policy["groups"]["light"]["colors"] == ["White", "Off White", "Light Blue"]
    assert "not measured appearance" in policy["notes"]


def resolve(**changes):
    # Keep test request construction explicit without duplicate keyword defaults.
    fields = dict(
        slot_id="slot1",
        base="selection",
        groups=[],
        colors=[],
        exclude_groups=[],
        exclude_colors=[],
    )
    fields.update(changes)
    return resolve_selection(ColorSelection(**fields), CATALOG_COLORS, ["Black", "Dark Blue"])


def test_unions_and_exact_exclusions_do_not_exclude_similarly_named_colors():
    result = resolve(groups=["light", "blue"], exclude_colors=["White"])
    assert result.needs_input is False
    assert "White" not in result.colors and "Off White" in result.colors
    assert "Blue" in result.colors and "Dark Blue" in result.colors
    assert len(result.colors) == len(set(result.colors))


def test_excluding_a_whole_family_is_distinct_from_excluding_one_color():
    result = resolve(groups=["light"], exclude_groups=["white"])
    assert "White" not in result.colors and "Off White" not in result.colors
    assert "Light Blue" in result.colors


def test_exact_blue_does_not_expand_to_blue_family_and_aliases_are_canonical():
    assert resolve(colors=["Blue"]).colors == ["Blue"]
    assert resolve(colors=["navy", "gray", "off-white", "淺藍色"]).colors == [
        "Dark Blue",
        "Grey",
        "Off White",
        "Light Blue",
    ]
    assert resolve(colors=["Gold"]).colors == ["Gold"]  # caller flags unavailable; never Yellow


def test_any_literal_other_and_any_except_are_three_different_permissions():
    assert resolve(base="any").colors is None
    assert resolve(colors=["Other"]).colors == ["Other"]
    result = resolve(base="any", exclude_groups=["blue"])
    assert result.colors and "Other" in result.colors
    assert not set(expand_group("blue", CATALOG_COLORS)) & set(result.colors)


def test_editing_current_keeps_remaining_values_but_replacement_does_not():
    assert resolve(base="current", colors=["White"], exclude_colors=["Black"]).colors == [
        "Dark Blue",
        "White",
    ]
    assert resolve(colors=["White"]).colors == ["White"]


def test_empty_or_missing_groups_never_become_any_color():
    for available in (None, [], ["White"]):
        result = resolve_selection(
            ColorSelection(
                slot_id="slot1",
                base="selection",
                groups=["dark"],
                colors=[],
                exclude_groups=[],
                exclude_colors=[],
            ),
            available,
            None,
        )
        assert result.needs_input and result.colors is None
    result = resolve(groups=["blue"], exclude_groups=["blue"])
    assert result.needs_input and result.colors is None


def test_any_with_inclusions_is_rejected_instead_of_loosening_permission():
    with pytest.raises(ValueError):
        resolve(base="any", groups=["blue"])
