import pytest

from app.barcodes import variants
from app.grocy import Grocy, GrocyError, GrocyUnknown

CODE = "012000171765"
BY = f"GET /api/stock/products/by-barcode/{CODE}"
FOUND = {"product": {"id": "7", "name": "Diet Pepsi", "default_best_before_days": "30"},
         "stock_amount": "2", "quantity_unit_stock": {"name": "Can"}}


def test_variants():
    assert variants("012000171765") == ["012000171765", "0012000171765"]
    assert variants("0012000171765") == ["0012000171765", "012000171765"]
    assert variants("4006381333931") == ["4006381333931"]
    assert variants("96385074") == ["96385074"]


def test_known_barcode(http):
    http.reply(BY, FOUND)
    assert Grocy(http.url, "k").by_barcode(CODE) == {
        "id": 7, "name": "Diet Pepsi", "stock": 2.0, "unit": "Can", "default_days": 30,
        "blocked": None}
    assert http.headers["GROCY-API-KEY"] == "k"


def test_unknown_barcode_is_none(http):
    http.reply(BY, {"error_message": f"No product with barcode {CODE} found"}, 400)
    assert Grocy(http.url, "k").by_barcode(CODE) is None


@pytest.mark.parametrize("status,body", [(400, {"error_message": "other"}), (500, {}),
                                         (401, {}), (200, "<html>"), (200, {})])
def test_failed_lookup_is_never_none(http, status, body):
    http.reply(BY, body, status)
    with pytest.raises(GrocyError):
        Grocy(http.url, "k").by_barcode(CODE)


def test_unreachable_raises():
    with pytest.raises(GrocyError):
        Grocy("http://127.0.0.1:1", "k").by_barcode(CODE)


def test_write_payloads(http):
    http.reply("POST /api/objects/products", {"created_object_id": "9"})
    http.reply("POST /api/objects/product_barcodes", {"created_object_id": "1"})
    http.reply("POST /api/stock/products/9/add", [])
    http.reply("POST /api/stock/products/9/consume", [])
    g = Grocy(http.url, "k")
    assert g.create_product("Milk", 2, 3, 7) == 9
    g.link_barcode(9, CODE)
    g.add(9, 2, "2999-12-31")
    g.consume(9, 1)
    assert [body for _, body in http.calls] == [
        {"name": "Milk", "location_id": 2, "qu_id_purchase": 3, "qu_id_stock": 3,
         "default_best_before_days": 7},
        {"product_id": 9, "barcode": CODE},
        {"amount": 2, "best_before_date": "2999-12-31", "transaction_type": "purchase"},
        {"amount": 1, "transaction_type": "consume", "spoiled": False}]


def test_write_timeout_is_unknown_and_not_retried(http):
    http.hanging.add("POST /api/stock/products/9/add")
    with pytest.raises(GrocyUnknown):
        Grocy(http.url, "k", timeout=0.1).add(9, 1, "2999-12-31")
    assert len(http.calls) == 1


def test_lists(http):
    http.reply("GET /api/objects/products", [{"id": "1", "name": "A", "qu_id_stock": "2", "active": 1}])
    assert Grocy(http.url, "k").products()[0]["id"] == 1


@pytest.mark.parametrize("extra,product,blocked", [
    ({}, {"enable_tare_weight_handling": "1"}, "tare"),
    ({"is_aggregated_amount": 1}, {}, "parent"),
    ({}, {"no_own_stock": 1}, "parent"),
])
def test_special_products_are_flagged(http, extra, product, blocked):
    http.reply(BY, {**FOUND, **extra, "product": {**FOUND["product"], **product}})
    assert Grocy(http.url, "k").by_barcode(CODE)["blocked"] == blocked
