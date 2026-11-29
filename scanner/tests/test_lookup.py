import pytest

from app.lookup import lookup

PATH = "GET /api/v2/product/012000171765.json?fields=product_name,brands,quantity"


def test_builds_a_name(http):
    http.reply(PATH, {"status": 1, "product": {"product_name": "Diet Pepsi", "brands": "Pepsi,PepsiCo", "quantity": "12 fl oz"}})
    assert lookup("012000171765", http.url) == "Diet Pepsi, 12 fl oz"
    assert http.headers["User-Agent"] == "pantry-scanner"


def test_adds_missing_brand(http):
    http.reply(PATH, {"status": 1, "product": {"product_name": "Whole Milk", "brands": "Acme"}})
    assert lookup("012000171765", http.url) == "Acme Whole Milk"


@pytest.mark.parametrize("status,body", [(404, {"status": 0}), (200, "<html>"), (200, []),
    (200, {"status": 1, "product": {"product_name": 5}}), (200, {"status": 1})])
def test_failures_give_empty_name(http, status, body):
    http.reply(PATH, body, status)
    assert lookup("012000171765", http.url) == ""


def test_timeout_gives_empty_name(http):
    http.hanging.add(PATH)
    assert lookup("012000171765", http.url, timeout=0.1) == ""
