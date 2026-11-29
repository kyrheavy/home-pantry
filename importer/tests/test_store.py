import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.store import Store


def test_batch_can_be_claimed_once(tmp_path):
    s = Store(tmp_path / "p.db")
    b = s.create_batch([{"name": "Eggs"}])
    assert s.claim(b) is True
    assert s.claim(b) is False
    assert Store(tmp_path / "p.db").claim(b) is False


def test_only_one_concurrent_claim_wins(tmp_path):
    b = Store(tmp_path / "p.db").create_batch([{"name": "Eggs"}])
    with ThreadPoolExecutor(8) as pool:
        won = list(pool.map(lambda _: Store(tmp_path / "p.db").claim(b), range(32)))
    assert won.count(True) == 1


def test_store_can_be_shared_between_threads(tmp_path):
    s = Store(tmp_path / "p.db")
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: s.remember(f"item {i}", i), range(32)))
    assert len(s.aliases()) == 32


def test_unknown_batch(tmp_path):
    s = Store(tmp_path / "p.db")
    assert s.claim("nope") is False
    assert s.rows("nope") == []


def test_rows_keep_order_and_content_across_instances(tmp_path):
    rows = [{"name": f"item {i}", "quantity": 1.5, "expiry_date": None} for i in range(12)]
    s = Store(tmp_path / "p.db")
    first = s.create_batch(rows)
    second = s.create_batch([{"name": "Other"}])
    assert first != second
    assert Store(tmp_path / "p.db").rows(first) == rows


def test_remember_normalizes_and_replaces(tmp_path):
    s = Store(tmp_path / "p.db")
    s.remember("  GV  WHL MLK ", 1)
    s.remember("gv whl mlk", 2)
    assert Store(tmp_path / "p.db").aliases() == {"gv whl mlk": 2}


def test_set_result_is_saved_for_that_row_only(tmp_path):
    s = Store(tmp_path / "p.db")
    b = s.create_batch([{"name": "Eggs"}, {"name": "Milk"}])
    s.set_result(b, 1, "failed", "no such unit")
    with sqlite3.connect(tmp_path / "p.db") as db:
        saved = db.execute(
            "SELECT idx, status, message FROM rows ORDER BY idx"
        ).fetchall()
    assert saved == [(0, None, None), (1, "failed", "no such unit")]
    assert s.rows(b) == [{"name": "Eggs"}, {"name": "Milk"}]


@pytest.mark.parametrize("batch, index", [("nope", 0), (None, 1)])
def test_set_result_rejects_unknown_row(tmp_path, batch, index):
    s = Store(tmp_path / "p.db")
    b = s.create_batch([{"name": "Eggs"}])
    with pytest.raises(KeyError):
        s.set_result(batch or b, index, "added", "")


def test_results_show_saved_and_pending_rows_in_order(tmp_path):
    s = Store(tmp_path / "p.db")
    b = s.create_batch([{"name": "Eggs"}, {"name": "Milk"}, {}])
    s.set_result(b, 1, "added", "Added.")
    assert Store(tmp_path / "p.db").results(b) == [
        {"index": 0, "name": "Eggs", "status": "pending", "message": ""},
        {"index": 1, "name": "Milk", "status": "added", "message": "Added."},
        {"index": 2, "name": None, "status": "pending", "message": ""},
    ]


def test_results_of_unknown_batch(tmp_path):
    assert Store(tmp_path / "p.db").results("nope") == []


def test_row_errors_are_saved_with_their_batch(tmp_path):
    s = Store(tmp_path / "p.db")
    errors = [{"position": 3, "reason": "bad"}, {"position": 1, "reason": "worse"}]
    first = s.create_batch([{"name": "Eggs"}], errors)
    second = s.create_batch([{"name": "Milk"}])
    again = Store(tmp_path / "p.db")
    assert again.row_errors(first) == [errors[1], errors[0]]
    assert again.row_errors(second) == [] and again.row_errors("nope") == []
