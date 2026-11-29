import pytest

from app.cooking import Use, parse_recipe, problems, prompt, run_cook
from app.grocy import GrocyError, GrocyUnknown
from app.parsing import ParseError
from app.store import Store


class Fake:
    def __init__(self):
        self.items = [{"id": 1, "name": "Black Beans", "qu_id_stock": 3},
                      {"id": 2, "name": "Rice", "qu_id_stock": 4},
                      {"id": 3, "name": "Old Jam", "qu_id_stock": 3, "active": 0}]
        self.have = {1: 3.0, 2: 500.0, 3: 1.0}
        self.used, self.failure = [], None

    def products(self):
        return [dict(p) for p in self.items]

    def units(self):
        return [{"id": 3, "name": "Can"}, {"id": 4, "name": "g"}]

    def stock(self):
        return dict(self.have)

    def consume(self, product_id, amount):
        if self.failure:
            raise self.failure
        self.used.append((product_id, amount))


@pytest.fixture
def fake():
    return Fake()


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "c.db"))


def use(index=0, include=True, product=1, quantity=1.0, unit=3):
    return Use(index, include, product, quantity, unit)


def batch(store, count):
    return store.create_batch([{"name": f"item {i}", "kind": "cook"} for i in range(count)])


def test_prompt_lists_only_active_products_in_stock(fake):
    fake.have = {1: 3.0, 2: 0, 3: 1.0}
    text = prompt(fake)
    assert '{"product": "Black Beans", "in_stock": 3, "unit": "Can"}' in text
    assert "Rice\", \"in_stock" not in text and "Old Jam" not in text


def test_parse_reads_rows_and_reports_bad_ones():
    rows, errors = parse_recipe('ok [{"product": " Rice ", "quantity": 100, "unit": "g", "recipe_amount": "1/2 cup"},'
                                '{"product": "Salt", "quantity": null, "unit": null, "recipe_amount": "a pinch"},'
                                '{"quantity": 1}]')
    assert rows[0] == {"name": "Rice", "quantity": 100.0, "unit": "g", "recipe_amount": "1/2 cup", "position": 1}
    # No amount is kept, for the user to fill in.
    assert rows[1]["quantity"] is None and rows[1]["unit"] == ""
    assert errors == [{"position": 3, "reason": "missing product"}]


@pytest.mark.parametrize("quantity", [0, -1, "2", True, 10**400])
def test_parse_never_invents_an_amount(quantity):
    import json
    rows, _ = parse_recipe(json.dumps([{"product": "Rice", "quantity": quantity}]))
    assert rows[0]["quantity"] is None


def test_parse_without_a_list_is_an_error():
    with pytest.raises(ParseError):
        parse_recipe("no list")


@pytest.mark.parametrize("decision,words", [
    (use(product=None), "Choose a product"), (use(product=99), "Choose a product"),
    (use(product=3), "Choose a product"), (use(quantity=0), "greater than zero"),
    (use(quantity=float("nan")), "greater than zero"), (use(unit=4), "stock unit"),
    (use(unit=None), "stock unit"), (use(quantity=4), "Only 3"),
])
def test_problems(fake, decision, words):
    assert words in problems(fake, [decision])[0]
    assert fake.used == []


def test_two_rows_of_one_product_are_added_up(fake):
    found = problems(fake, [use(0, quantity=2), use(1, quantity=2)])
    assert set(found) == {0, 1} and "Only 3" in found[1]


def test_unticked_rows_are_ignored(fake):
    assert problems(fake, [use(include=False, product=None)]) == {}


@pytest.mark.parametrize("change", [{"enable_tare_weight_handling": 1}, {"no_own_stock": "1"}])
def test_weighed_and_parent_products_are_refused(fake, change):
    fake.items[0].update(change)
    assert "in Grocy" in problems(fake, [use()])[0]


def test_a_product_with_children_is_refused(fake):
    fake.items[1]["parent_product_id"] = 1
    assert "in Grocy" in problems(fake, [use()])[0]


def test_run_uses_ticked_rows_once(fake, store):
    number = batch(store, 2)
    results = run_cook(fake, store, number, [use(0, quantity=2), use(1, include=False)])
    assert [r["status"] for r in results] == ["used", "skipped"] and fake.used == [(1, 2.0)]
    with pytest.raises(Exception):
        run_cook(fake, store, number, [use(0)])
    assert len(fake.used) == 1


def test_run_with_any_problem_uses_nothing_and_can_be_retried(fake, store):
    number = batch(store, 2)
    assert run_cook(fake, store, number, [use(0), use(1, quantity=50)]) is None
    assert fake.used == []
    assert run_cook(fake, store, number, [use(0), use(1, include=False)]) is not None


@pytest.mark.parametrize("error,status", [(GrocyError("no"), "failed"), (GrocyUnknown("?"), "unknown"),
                                          (RuntimeError(), "unknown")])
def test_run_reports_write_errors_without_retry(fake, store, error, status):
    fake.failure = error
    results = run_cook(fake, store, batch(store, 1), [use()])
    assert results[0]["status"] == status
