import pytest

from app.matching import normalize, suggest

P = [{"id": 1, "name": "Whole Milk"}, {"id": 2, "name": "Eggs"}]


def test_normalize_casefolds_trims_and_collapses_spaces():
    assert normalize("  GV \t WHL\n MLK ") == "gv whl mlk"
    assert normalize("STRASSE") == normalize("Straße")


def test_alias_beats_name():
    assert suggest("GV  WHL MLK", P, {"gv whl mlk": 1}) == 1
    assert suggest("Eggs", P, {"eggs": 1}) == 1


def test_stale_alias_is_ignored():
    assert suggest("GV WHL MLK", P, {"gv whl mlk": 99}) is None


def test_stale_alias_falls_back_to_name():
    assert suggest("Eggs", P, {"eggs": 99}) == 2


def test_close_name_matches_and_unrelated_does_not():
    assert suggest("whole milk", P, {}) == 1
    assert suggest("Egg", P, {}) == 2
    assert suggest("Dish soap", P, {}) is None


def test_no_products():
    assert suggest("Eggs", [], {}) is None


@pytest.mark.parametrize(
    "name, product",
    [
        ("oat milk", "Goat Milk"),
        ("salted butter", "Unsalted Butter"),
        ("unsalted butter", "Salted Butter"),
        ("pears", "Peas"),
        ("peas", "Pears"),
        ("rice", "Ice"),
        ("2% milk", "1% Milk"),
        ("chocolate milk 1%", "Chocolate Milk 2%"),
        ("apple juice", "Pineapple Juice"),
        ("ground beef 80/20", "Ground Beef 90/10"),
    ],
)
def test_similar_but_different_food_does_not_match(name, product):
    assert suggest(name, [{"id": 1, "name": product}], {}) is None


@pytest.mark.parametrize(
    "name, product",
    [
        ("pea", "Peas"),
        ("Eggs", "Egg"),
        ("tomatoes", "Tomato"),
        ("tomato", "Tomatoes"),
        ("whole milks", "Whole Milk"),
    ],
)
def test_plural_difference_matches(name, product):
    assert suggest(name, [{"id": 1, "name": product}], {}) == 1


def test_rejected_closest_candidate_does_not_hide_an_acceptable_one():
    products = [{"id": 1, "name": "Chocolate Cookies 2"}, {"id": 2, "name": "Chocolate Cookie 1"}]
    assert suggest("chocolate cookies 1", products, {}) == 2


def test_duplicate_normalized_names_resolve_to_the_first():
    products = [{"id": 1, "name": "Eggs"}, {"id": 2, "name": " EGGS "}]
    assert suggest("eggs", products, {}) == 1
