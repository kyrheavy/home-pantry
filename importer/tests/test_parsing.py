import json

import pytest

from app.parsing import ParseError, Row, parse

ITEM = '{"name":"Milk","quantity":2,"unit":"carton","location":"Fridge","expiry_date":"2026-12-05","expiry_estimated":true}'


def item(**changes):
    return json.dumps({**json.loads(ITEM), **changes})


def test_reads_fenced_json_with_surrounding_text():
    rows, errors = parse(f"Here you go:\n```json\n[{ITEM}]\n```\nEnjoy")
    assert rows[0].name == "Milk" and rows[0].quantity == 2 and errors == []


@pytest.mark.parametrize("bad", ["0", "-1", '"two"', "Infinity", "NaN"])
def test_rejects_bad_quantity_and_keeps_good_rows(bad):
    rows, errors = parse(f'[{ITEM},{ITEM.replace(":2,", f":{bad},")}]')
    assert len(rows) == 1 and errors[0].index == 1 and "quantity" in errors[0].reason


def test_rejects_impossible_date():
    _, errors = parse(f'[{ITEM.replace("2026-12-05", "2026-02-30")}]')
    assert "expiry_date" in errors[0].reason


def test_no_list_raises():
    with pytest.raises(ParseError):
        parse("sorry, I cannot read that")


def test_returns_all_fields():
    rows, _ = parse(f"[{ITEM}]")
    assert rows == [Row("Milk", 2.0, "carton", "Fridge", "2026-12-05", True, 1)]


def test_null_date_is_accepted():
    rows, errors = parse(f"[{item(expiry_date=None, expiry_estimated=False)}]")
    assert rows[0].expiry_date is None and errors == []


@pytest.mark.parametrize("bad", [True, None, 10**400], ids=["bool", "null", "huge"])
def test_rejects_non_numeric_or_oversized_quantity(bad):
    rows, errors = parse(f"[{item(quantity=bad)}]")
    assert rows == [] and "quantity" in errors[0].reason


@pytest.mark.parametrize(
    "field, bad",
    [
        ("name", ""),
        ("name", "   "),
        ("name", 5),
        ("unit", 5),
        ("location", ["Fridge"]),
        ("expiry_date", "05/12/2026"),
        ("expiry_date", "20261205"),
        ("expiry_date", 2026),
        ("expiry_estimated", "true"),
        ("expiry_estimated", None),
    ],
)
def test_rejects_bad_field(field, bad):
    rows, errors = parse(f"[{item(**{field: bad})}]")
    assert rows == [] and field in errors[0].reason


@pytest.mark.parametrize("field", json.loads(ITEM))
def test_rejects_missing_field(field):
    data = json.loads(ITEM)
    del data[field]
    rows, errors = parse(json.dumps([data]))
    assert rows == [] and field in errors[0].reason


def test_blank_unit_and_location_are_left_for_review():
    rows, errors = parse(f"[{item(unit=None, location=' ')}]")
    assert (rows[0].unit, rows[0].location, errors) == ("", "", [])


def test_rejects_entry_that_is_not_an_object():
    rows, errors = parse(f'[{ITEM},"eggs"]')
    assert len(rows) == 1 and errors[0].index == 1 and "object" in errors[0].reason


@pytest.mark.parametrize("before", ["See [note] below.", "Source [1]:", "Skipped: []"])
def test_ignores_brackets_before_the_list(before):
    rows, errors = parse(f"{before}\n[{ITEM}]")
    assert len(rows) == 1 and errors == []


def test_empty_list_gives_no_rows():
    assert parse("[]") == ([], [])


@pytest.mark.parametrize(
    "text",
    ["", ITEM, f"[{ITEM},", "[" * 100000, "[" + "1" * 5000 + "]"],
)
def test_unreadable_input_raises(text):
    with pytest.raises(ParseError):
        parse(text)


@pytest.mark.parametrize(
    "text",
    [
        f"[{ITEM}]\n[{ITEM}]",
        f'Skipped: [{{"name":"bag"}}]\n[{ITEM}]',
    ],
    ids=["two-lists", "skipped-then-items"],
)
def test_several_lists_raise(text):
    with pytest.raises(ParseError, match="several lists"):
        parse(text)


@pytest.mark.parametrize(
    "text",
    [
        f"[{ITEM},]\n[{ITEM}]",
        f"[{ITEM}]\n[{ITEM},]",
        f"Skipped: []\n[{ITEM},{ITEM},",
        f'[{ITEM[:-1]} "tags":[], {ITEM},',
        f'[{ITEM[:-1]},"alt":[{ITEM}] oops}}]',
        f"[ \n {ITEM},",
    ],
    ids=["broken-then-good", "good-then-broken", "empty-then-truncated",
         "nested-empty", "nested-items", "spaced-truncated"],
)
def test_broken_item_list_raises(text):
    with pytest.raises(ParseError, match="incomplete or malformed"):
        parse(text)


def test_empty_date_is_treated_like_null():
    rows, errors = parse(f"[{item(expiry_date='')}]")
    assert rows[0].expiry_date is None and errors == []


def test_rows_keep_their_pasted_position():
    rows, errors = parse(f"[{ITEM},{item(quantity=0)},{ITEM}]")
    assert [row.position for row in rows] == [1, 3] and errors[0].index == 1
