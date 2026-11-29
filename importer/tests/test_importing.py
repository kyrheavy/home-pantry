import math

import pytest

from app.grocy import GrocyError, GrocyUnknown
from app.importing import AlreadyImported, Decision, problems, run_import
from app.store import Store


class FakeGrocy:
    """In-memory stand-in for Grocy that records calls."""

    def __init__(self):
        self.stock = [{"id": 1, "name": "Milk", "qu_id_stock": 2}]
        self.created, self.added = [], []
        self.add_calls = self.create_calls = 0
        self.fail_first_add = self.fail_first_create = self.fail_reads = None

    def products(self):
        if self.fail_reads:
            raise self.fail_reads
        return [dict(product) for product in self.stock]

    def locations(self):
        return [{"id": 5, "name": "Fridge"}]

    def units(self):
        return [{"id": 2, "name": "Piece"}, {"id": 3, "name": "Gram"}]

    def create_product(self, name, location_id, unit_id):
        self.create_calls += 1
        if self.fail_first_create and self.create_calls == 1:
            raise self.fail_first_create
        product = {"id": 100 + len(self.created), "name": name,
                   "location_id": location_id, "qu_id_stock": unit_id}
        self.created.append(product)
        self.stock.append(product)
        return product["id"]

    def add_stock(self, product_id, amount, best_before, location_id):
        self.add_calls += 1
        if self.fail_first_add and self.add_calls == 1:
            raise self.fail_first_add
        self.added.append({"product_id": product_id, "amount": amount,
                           "best_before": best_before, "location_id": location_id})


@pytest.fixture
def fake():
    return FakeGrocy()


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "p.db")


@pytest.fixture
def batch(store):
    return store.create_batch([{"name": "GV WHL MLK"}, {"name": "Oats"}])


def decision(index=0, **changes):
    values = dict(index=index, include=True, name="Oats", product_id=None,
                  quantity=1.0, unit_id=2, location_id=5, expiry_date="2026-12-05")
    return Decision(**{**values, **changes})


def statuses(result):
    return [r["status"] for r in result]


def saved(store, batch):
    with store._connect() as db:
        return db.execute(
            "SELECT idx, status, message FROM rows WHERE batch_id = ? ORDER BY idx", (batch,)
        ).fetchall()


def test_blank_date_means_never_expires(fake, store, batch):
    run_import(fake, store, batch, [decision(expiry_date=None)])
    assert fake.added[0]["best_before"] == "2999-12-31"


def test_empty_text_date_means_never_expires(fake, store, batch):
    run_import(fake, store, batch, [decision(expiry_date="")])
    assert fake.added[0]["best_before"] == "2999-12-31"


def test_row_values_are_sent_to_grocy(fake, store, batch):
    run_import(fake, store, batch, [decision(name="  Rolled   Oats ", quantity=2.5, unit_id=3)])
    assert fake.created == [{"id": 100, "name": "Rolled Oats", "location_id": 5, "qu_id_stock": 3}]
    assert fake.added == [{"product_id": 100, "amount": 2.5,
                           "best_before": "2026-12-05", "location_id": 5}]


def test_duplicate_new_items_create_one_product(fake, store, batch):
    run_import(fake, store, batch, [decision(0, name="Oats"), decision(1, name="oats ")])
    assert len(fake.created) == 1 and len(fake.added) == 2


def test_new_name_reuses_existing_product(fake, store, batch):
    run_import(fake, store, batch, [decision(name=" MILK ")])
    assert fake.created == [] and fake.added[0]["product_id"] == 1


def test_second_confirm_adds_nothing(fake, store, batch):
    run_import(fake, store, batch, [decision()])
    with pytest.raises(AlreadyImported):
        run_import(fake, store, batch, [decision()])
    assert len(fake.added) == 1


def test_unknown_batch_adds_nothing(fake, store):
    with pytest.raises(AlreadyImported):
        run_import(fake, store, "nope", [decision()])
    assert fake.added == [] and fake.created == []


def test_unreachable_grocy_does_not_consume_the_batch(fake, store, batch):
    fake.fail_reads = GrocyError("unreachable")
    with pytest.raises(GrocyError):
        run_import(fake, store, batch, [decision()])
    fake.fail_reads = None
    assert run_import(fake, store, batch, [decision()])[0]["status"] == "added"


def test_unit_mismatch_is_not_added(fake, store, batch):
    result = run_import(fake, store, batch, [decision(product_id=1, unit_id=999)])
    assert result[0]["status"] == "failed" and fake.added == []


@pytest.mark.parametrize("changes", [{"product_id": 1}, {"name": "milk"}])
def test_known_unit_that_differs_from_stock_unit_is_not_added(fake, store, batch, changes):
    result = run_import(fake, store, batch, [decision(unit_id=3, **changes)])
    assert result[0]["status"] == "failed" and "unit" in result[0]["message"]
    assert fake.added == [] and fake.created == []


def test_unit_mismatch_with_a_just_created_product(fake, store, batch):
    result = run_import(fake, store, batch, [decision(0), decision(1, unit_id=3)])
    assert statuses(result) == ["added", "failed"]
    assert len(fake.created) == 1 and len(fake.added) == 1


@pytest.mark.parametrize("changes", [
    {"quantity": 0}, {"quantity": -1}, {"quantity": math.nan}, {"quantity": math.inf},
    {"quantity": 10**400}, {"quantity": "2"}, {"quantity": None}, {"quantity": True},
    {"expiry_date": "2026-02-30"}, {"expiry_date": "20261205"}, {"expiry_date": "soon"},
    {"expiry_date": 5},
    {"product_id": 999}, {"unit_id": 999}, {"unit_id": None}, {"location_id": 999},
    {"location_id": None}, {"name": "  "}, {"name": None},
])
def test_invalid_decision_is_failed_and_others_continue(fake, store, batch, changes):
    result = run_import(fake, store, batch, [decision(0, **changes), decision(1)])
    assert statuses(result) == ["failed", "added"]
    assert result[0]["message"]
    assert len(fake.added) == 1


def test_blank_name_is_fine_for_an_existing_product(fake, store, batch):
    result = run_import(fake, store, batch, [decision(product_id=1, name="")])
    assert result[0]["status"] == "added"


@pytest.mark.parametrize("index", [2, -1, None, "0"])
def test_index_outside_batch_is_failed(fake, store, batch, index):
    result = run_import(fake, store, batch, [decision(index)])
    assert [(r["index"], r["status"]) for r in result] == [
        (0, "skipped"), (1, "skipped"), (index, "failed")]
    assert fake.added == [] and fake.created == []


def test_duplicated_index_never_adds_twice(fake, store, batch):
    result = run_import(fake, store, batch, [decision(0), decision(0), decision(1)])
    assert [(r["index"], r["status"]) for r in result] == [(0, "failed"), (1, "added")]
    assert len(fake.added) == 1


def test_excluded_and_missing_rows_are_skipped(fake, store, batch):
    result = run_import(fake, store, batch, [decision(0, include=False, quantity=-1)])
    assert statuses(result) == ["skipped", "skipped"]
    assert fake.added == [] and fake.created == []


def test_results_are_ordered_complete_and_saved(fake, store, batch):
    result = run_import(fake, store, batch, [decision(1)])
    assert [set(r) for r in result] == [{"index", "name", "status", "message"}] * 2
    assert [(r["index"], r["name"]) for r in result] == [(0, "GV WHL MLK"), (1, "Oats")]
    assert saved(store, batch) == [(r["index"], r["status"], r["message"]) for r in result]


def test_timeout_is_unknown_and_others_continue(fake, store, batch):
    fake.fail_first_add = GrocyUnknown("timeout")
    result = run_import(fake, store, batch, [decision(0), decision(1)])
    assert [r["status"] for r in result] == ["unknown", "added"] and fake.add_calls == 2
    assert "check Grocy" in result[0]["message"]


def test_refused_add_is_failed(fake, store, batch):
    fake.fail_first_add = GrocyError("Grocy refused")
    result = run_import(fake, store, batch, [decision(0), decision(1)])
    assert statuses(result) == ["failed", "added"]
    assert "Grocy refused" in result[0]["message"]
    assert len(fake.created) == 1


def test_unknown_create_is_not_repeated(fake, store, batch):
    fake.fail_first_create = GrocyUnknown("timeout")
    third = store.create_batch([{"name": "a"}, {"name": "b"}, {"name": "c"}])
    result = run_import(fake, store, third, [
        decision(0), decision(1, name="OATS "), decision(2, name="Rice")])
    assert statuses(result) == ["unknown", "unknown", "added"]
    assert fake.create_calls == 2 and len(fake.added) == 1


def test_refused_create_is_failed_and_may_be_tried_again(fake, store, batch):
    fake.fail_first_create = GrocyError("refused")
    result = run_import(fake, store, batch, [decision(0), decision(1)])
    assert statuses(result) == ["failed", "added"]


@pytest.mark.parametrize("where, expected", [
    ("fail_first_add", "unknown"), ("fail_first_create", "unknown")])
def test_unexpected_write_error_does_not_hide_other_rows(fake, store, batch, where, expected):
    setattr(fake, where, RuntimeError("boom"))
    result = run_import(fake, store, batch, [decision(0), decision(1, name="Rice")])
    assert statuses(result) == [expected, "added"]


def test_unexpected_error_before_writing_is_failed(fake, store, batch):
    result = run_import(fake, store, batch, [decision(0, name=["x"]), decision(1)])
    assert statuses(result) == ["failed", "added"]


def test_alias_failure_after_add_keeps_results(fake, store, batch, monkeypatch):
    def broken(*args):
        raise OSError("disk full")

    monkeypatch.setattr(store, "remember", broken)
    result = run_import(fake, store, batch, [decision(0), decision(1)])
    assert statuses(result) == ["added", "added"] and len(fake.added) == 2


def test_final_save_failure_keeps_results_and_started_mark(fake, store, batch, monkeypatch):
    save = store.set_result

    def broken_after_start(batch_id, index, status, message):
        if status != "unknown":
            raise OSError("disk full")
        save(batch_id, index, status, message)

    monkeypatch.setattr(store, "set_result", broken_after_start)
    result = run_import(fake, store, batch, [decision(0), decision(1)])
    assert statuses(result) == ["added", "added"] and len(fake.added) == 2
    assert [row[1] for row in saved(store, batch)] == ["unknown", "unknown"]


def test_row_is_not_written_if_its_start_cannot_be_saved(fake, store, batch, monkeypatch):
    save = store.set_result

    def broken_for_first_row(batch_id, index, status, message):
        if index == 0:
            raise OSError("disk full")
        save(batch_id, index, status, message)

    monkeypatch.setattr(store, "set_result", broken_for_first_row)
    result = run_import(fake, store, batch, [decision(0), decision(1, name="Rice")])
    assert statuses(result) == ["failed", "added"]
    assert fake.create_calls == 1 and fake.add_calls == 1


@pytest.mark.parametrize("where", ["fail_first_create", "fail_first_add"])
def test_killed_write_stays_saved_as_unknown(fake, store, batch, where):
    setattr(fake, where, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        run_import(fake, store, batch, [decision(0), decision(1)])
    assert saved(store, batch) == [
        (0, "unknown", "Import started; check Grocy."), (1, None, None)]


def test_confirmed_match_is_remembered(fake, store, batch):
    run_import(fake, store, batch, [decision(0, name="GV MLK", product_id=1)])
    assert store.aliases()["gv whl mlk"] == 1


@pytest.mark.parametrize("error", [GrocyError("no"), GrocyUnknown("timeout")])
def test_alias_not_remembered_unless_added(fake, store, batch, error):
    fake.fail_first_add = error
    run_import(fake, store, batch, [decision(0, product_id=1)])
    assert store.aliases() == {}


def test_problems_lists_included_rows_that_would_be_rejected(fake):
    found = problems(fake, [
        decision(0, product_id=1, unit_id=3),
        decision(1, unit_id=None),
        decision(2, include=False, unit_id=None),
        decision(3, name="Rice", unit_id=2),
        decision(4, name="rice", unit_id=3),
        decision(5, name="milk", unit_id=3),
    ])
    assert sorted(found) == [0, 1, 4, 5]
    assert "stock unit" in found[0] and "unit" in found[1]
    assert fake.create_calls == 0 and fake.add_calls == 0


def test_problems_raises_when_grocy_cannot_be_read(fake):
    fake.fail_reads = GrocyError("down")
    with pytest.raises(GrocyError):
        problems(fake, [decision()])


@pytest.mark.parametrize("active", [0, "0"])
def test_inactive_product_cannot_be_chosen(fake, store, batch, active):
    fake.stock[0]["active"] = active
    chosen = [decision(0, name="x", product_id=1)]
    assert "does not exist" in problems(fake, chosen)[0]
    assert statuses(run_import(fake, store, batch, chosen))[0] == "failed"
    assert fake.added == [] and fake.created == []


@pytest.mark.parametrize("active", [0, "0"])
def test_new_name_of_an_inactive_product_is_rejected(fake, store, batch, active):
    fake.stock[0]["active"] = active
    chosen = [decision(0, name=" milk ")]
    assert "inactive product" in problems(fake, chosen)[0]
    result = run_import(fake, store, batch, chosen)
    assert result[0]["status"] == "failed" and "inactive product" in result[0]["message"]
    assert fake.added == [] and fake.created == []


@pytest.mark.parametrize("active", [1, "1"])
def test_active_product_is_used(fake, store, batch, active):
    fake.stock[0]["active"] = active
    run_import(fake, store, batch, [decision(0, name="milk")])
    assert fake.created == [] and fake.added[0]["product_id"] == 1


def test_active_product_wins_over_an_inactive_one_with_the_same_name(fake, store, batch):
    fake.stock.insert(0, {"id": 9, "name": "MILK", "qu_id_stock": 2, "active": 0})
    chosen = [decision(0, name="milk")]
    assert problems(fake, chosen) == {}
    run_import(fake, store, batch, chosen)
    assert fake.added[0]["product_id"] == 1
