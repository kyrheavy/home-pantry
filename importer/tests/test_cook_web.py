import json
import re

import pytest

from app.store import Store
from app.web import create_app
from test_cooking import Fake
from test_web import Form

PASTE = json.dumps([
    {"product": "black beans", "quantity": 2, "unit": "can", "recipe_amount": "2 cans"},
    {"product": "Saffron", "quantity": 1, "unit": "g", "recipe_amount": "a pinch"},
    {"product": "Rice", "quantity": 1, "unit": "can", "recipe_amount": "<b>1 cup</b>"},
])


@pytest.fixture
def fake():
    return Fake()


@pytest.fixture
def client(fake, tmp_path):
    return create_app(fake, Store(str(tmp_path / "w.db"))).test_client()


def review(client):
    return client.post("/cook/preview", data={"text": PASTE})


def test_cook_page_has_prompt_and_copy_button(client):
    page = client.get("/cook").text
    assert "Black Beans" in page and 'id="copy"' in page and "/static/cook.js" in page
    assert client.get("/static/cook.js").status_code == 200
    assert 'href="/cook"' in client.get("/").text


def test_grocy_down_keeps_the_page(client, fake):
    from app.grocy import GrocyError

    def down():
        raise GrocyError("Grocy is away.")
    fake.stock = down
    page = client.get("/cook")
    assert page.status_code == 502 and "Grocy is away." in page.text
    assert PASTE[:10] and "Saffron" in review(client).text


def test_review_ticks_only_safe_rows_and_writes_nothing(client, fake):
    reply = review(client)
    form = Form(reply.text)
    assert "include-0" in form.data and "include-1" not in form.data and "include-2" not in form.data
    assert form.data["product-0"] == "1" and form.data["product-1"] == ""
    assert "<b>1 cup" not in reply.text and fake.used == []


def test_check_writes_nothing_then_use_writes_once(client, fake):
    form = Form(review(client).text)
    checked = client.post(form.action, data={**form.data, "action": "check"})
    assert checked.status_code == 200 and fake.used == []
    done = client.post(form.action, data={**form.data, "action": "use"})
    assert done.status_code == 200 and fake.used == [(1, 2.0)]
    again = client.post(form.action, data={**form.data, "action": "use"})
    assert again.status_code == 409 and len(fake.used) == 1


def test_enter_key_button_only_checks(client):
    page = review(client).text
    assert re.search(r'<button[^>]*value="(\w+)"', page)[1] == "check"


def test_problem_is_shown_and_nothing_used(client, fake):
    form = Form(review(client).text)
    reply = client.post(form.action, data={**form.data, "quantity-0": "9", "action": "use"})
    assert reply.status_code == 422 and "Only 3" in reply.text and fake.used == []
    assert Form(reply.text).data["quantity-0"] == "9"


def test_nothing_ticked(client, fake):
    form = Form(review(client).text)
    data = {k: v for k, v in form.data.items() if not k.startswith("include")}
    assert client.post(form.action, data={**data, "action": "use"}).status_code == 422


def test_cook_and_import_batches_cannot_be_crossed(client, fake):
    cook = Form(review(client).text).action
    assert client.post(cook.replace("/cook/confirm/", "/confirm/"), data={"action": "add"}).status_code == 404
    item = [{"name": "Rice", "quantity": 1, "unit": "g", "location": None, "expiry_date": None, "expiry_estimated": False}]
    fake.locations = lambda: []
    added = Form(client.post("/preview", data={"text": json.dumps(item)}).text).action
    assert client.post(added.replace("/confirm/", "/cook/confirm/"), data={"action": "use"}).status_code == 404
    assert fake.used == []
