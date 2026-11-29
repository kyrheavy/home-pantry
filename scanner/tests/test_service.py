import pytest

from app.grocy import GrocyError, GrocyUnknown
from app.service import Invalid, Service
from fakes import CODE, NEW, FakeGrocy

FORM = {"name": "Beans", "location_id": 2, "unit_id": 3, "default_days": 7,
        "product_id": None, "quantity": 1, "expiry": None}


@pytest.fixture
def fake():
    return FakeGrocy()


@pytest.fixture
def svc(fake):
    return Service(fake, lambda code: "Beans")


def test_known_item(svc, fake):
    fake.default_days = 7
    assert svc.identify(CODE) == {
        "known": True, "barcode": CODE, "days": 7,
        "product": {"name": "Diet Pepsi", "stock": 3.0, "unit": "Can", "blocked": None}}


@pytest.mark.parametrize("days", [0, -1])
def test_no_default_no_date(svc, fake, days):
    fake.default_days = days
    assert svc.identify(CODE)["days"] == 0


def test_other_upc_spelling_is_known(svc):
    assert svc.identify("0" + CODE)["known"] is True


def test_new_item(svc, fake):
    fake.items.append({"id": 2, "name": " beans ", "active": 1})
    fake.items.append({"id": 3, "name": "Old", "active": 0})
    item = svc.identify(NEW)
    assert (item["known"], item["name"], item["suggested_id"]) == (False, "Beans", 2)
    assert [p["id"] for p in item["products"]] == [2, 1]
    assert item["units"] == [{"id": 3, "name": "Can"}]


def test_failed_lookup_is_not_new(svc, fake):
    fake.fail_once("by_barcode")
    with pytest.raises(GrocyError):
        svc.identify(NEW)


def test_add_blank_expiry_never_expires(svc, fake):
    assert svc.act("t", CODE, "add", 2, None)["status"] == "ok"
    assert fake.added == [(1, 2, "2999-12-31")]


def test_same_token_changes_stock_once(svc, fake):
    first = svc.act("t1", CODE, "add", 1, "2026-02-01")
    assert svc.act("t1", CODE, "add", 1, "2026-02-01") == first
    assert fake.added == [(1, 1, "2026-02-01")]


def test_use(svc, fake):
    assert svc.act("t", CODE, "use", 3, None)["status"] == "ok"
    assert fake.consumed == [(1, 3)]


def test_use_more_than_stock_is_refused(svc, fake):
    fake.stock = 1
    reply = svc.act("t2", CODE, "use", 2, None)
    assert reply["status"] == "failed" and "1 Can" in reply["message"] and fake.consumed == []


def test_act_on_unlinked_barcode_fails(svc, fake):
    assert svc.act("t", NEW, "add", 1, None)["status"] == "failed"
    assert fake.added == []


@pytest.mark.parametrize("error,status", [(GrocyError("no"), "failed"), (GrocyUnknown("?"), "unknown")])
def test_write_errors(svc, fake, error, status):
    fake.fail_once("add", error)
    assert svc.act("t", CODE, "add", 1, None)["status"] == status
    assert svc.act("t", CODE, "add", 1, None)["status"] == status and fake.added == []


def test_create(svc, fake):
    assert svc.create("t", NEW, FORM)["status"] == "ok"
    assert fake.created == [("Beans", 2, 3, 7)] and fake.linked == [(2, NEW)]
    assert fake.added == [(2, 1, "2999-12-31")]
    svc.create("t", NEW, FORM)
    assert len(fake.added) == 1


def test_create_link_to_existing(svc, fake):
    assert svc.create("t", NEW, {**FORM, "product_id": 1, "name": ""})["status"] == "ok"
    assert fake.created == [] and fake.linked == [(1, NEW)]


def test_create_resumes_without_duplicate(svc, fake):
    fake.fail_once("link_barcode")
    reply = svc.create("t3", NEW, FORM)
    assert reply["status"] == "failed" and "created" in reply["message"]
    assert svc.identify(NEW)["suggested_id"] == 2
    assert svc.create("t4", NEW, FORM)["status"] == "ok"
    assert len(fake.created) == 1 and len(fake.added) == 1


def test_failed_add_after_create_lists_steps(svc, fake):
    fake.fail_once("add", GrocyUnknown("timeout"))
    reply = svc.create("t", NEW, FORM)
    assert reply["status"] == "unknown"
    assert "created" in reply["message"] and "linked" in reply["message"]


def test_known_barcode_refuses_create(svc, fake):
    assert svc.create("t", CODE, FORM)["status"] == "failed" and fake.created == []


def test_existing_name_refuses_create(svc, fake):
    reply = svc.create("t", NEW, {**FORM, "name": "diet  pepsi"})
    assert reply["status"] == "failed" and "Diet Pepsi" in reply["message"] and fake.created == []


@pytest.mark.parametrize("change", [{"name": " "}, {"location_id": 99}, {"unit_id": None},
                                    {"product_id": 99}])
def test_create_bad_ids(svc, fake, change):
    with pytest.raises(Invalid):
        svc.create("t", NEW, {**FORM, **change})
    assert fake.created == [] and fake.linked == [] and fake.added == []


@pytest.mark.parametrize("flag,word", [("tare", "weighed"), ("parent", "parent")])
@pytest.mark.parametrize("action", ["add", "use"])
def test_special_products_are_left_to_grocy(svc, fake, flag, word, action):
    fake.special = flag
    reply = svc.act("t", CODE, action, 1, None)
    assert reply["status"] == "failed" and word in reply["message"]
    assert fake.added == [] and fake.consumed == []
    assert svc.identify(CODE)["product"]["blocked"]


def test_similar_names_are_offered_first(svc, fake):
    fake.items = [{"id": 1, "name": "Apples", "active": 1},
                  {"id": 2, "name": "Whole Milk", "active": 1}]
    svc._lookup = lambda code: "Great Value Whole Milk, 1 gal"
    item = svc.identify(NEW)
    assert item["suggested_id"] is None
    assert item["similar"] == [2]


def test_one_shared_word_is_not_similar(svc, fake):
    fake.items = [{"id": 1, "name": "Oat Milk", "active": 1}]
    svc._lookup = lambda code: "Whole Milk"
    item = svc.identify(NEW)
    assert item["suggested_id"] is None and item["similar"] == []


def test_choices_carry_shelf_life(svc, fake):
    fake.items[0]["default_best_before_days"] = "14"
    assert svc.identify(NEW)["products"][0]["days"] == 14


def test_inactive_twin_is_explained(svc, fake):
    fake.items.append({"id": 2, "name": "Old Beans", "active": 0})
    reply = svc.create("t", NEW, {**FORM, "name": "old beans"})
    assert reply["status"] == "failed" and "inactive" in reply["message"] and fake.created == []


@pytest.mark.parametrize("items,word", [
    ([{"id": 1, "name": "Flour", "active": 1, "enable_tare_weight_handling": "1"}], "weighed"),
    ([{"id": 1, "name": "Milk", "active": 1, "no_own_stock": 1}], "parent"),
    ([{"id": 1, "name": "Milk", "active": 1},
      {"id": 2, "name": "Oat Milk", "active": 1, "parent_product_id": "1"}], "parent"),
])
def test_new_barcode_cannot_be_linked_to_a_special_product(svc, fake, items, word):
    fake.items = items
    reply = svc.create("t", NEW, {**FORM, "product_id": 1})
    assert reply["status"] == "failed" and word in reply["message"]
    assert fake.linked == [] and fake.added == []
