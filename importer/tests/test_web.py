import json
import re
from html.parser import HTMLParser

import pytest

from app import web
from app.grocy import GrocyError, GrocyUnknown
from app.store import Store
from app.web import create_app, from_env


class FakeGrocy:
    def __init__(self):
        self.stock = [{"id": 1, "name": "Milk", "qu_id_stock": 2}]
        self.writes = []
        self.down = None
        self.fail_add = None

    def _read(self, value):
        if self.down:
            raise self.down
        return value

    def products(self):
        return self._read([dict(p) for p in self.stock])

    def units(self):
        return self._read([
            {"id": 2, "name": "Piece", "name_plural": "Pieces"},
            {"id": 3, "name": "Gram", "name_plural": None},
        ])

    def locations(self):
        return self._read([{"id": 5, "name": "Fridge"}])

    def create_product(self, name, location_id, unit_id):
        self.writes.append(("create", name))
        self.stock.append({"id": 100, "name": name, "qu_id_stock": unit_id})
        return 100

    def add_stock(self, product_id, amount, best_before, location_id):
        if self.fail_add:
            raise self.fail_add
        self.writes.append(("add", product_id, amount, best_before, location_id))


class Form(HTMLParser):
    """Collect what a browser would submit from the page's form."""

    def __init__(self, html):
        super().__init__()
        self.action, self.data, self.options = None, {}, {}
        self._select = self._textarea = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.action = a["action"]
        elif tag == "input" and "name" in a:
            if a.get("type") != "checkbox" or "checked" in a:
                self.data[a["name"]] = a.get("value", "on")
        elif tag == "select":
            self._select = a["name"]
            self.options[self._select] = []
        elif tag == "option":
            self.options[self._select].append(a["value"])
            if "selected" in a or self._select not in self.data:
                self.data[self._select] = a["value"]
        elif tag == "textarea":
            self._textarea = a["name"]
            self.data[self._textarea] = ""

    def handle_data(self, data):
        if self._textarea:
            self.data[self._textarea] += data

    def handle_endtag(self, tag):
        if tag == "textarea":
            self.data[self._textarea] = self.data[self._textarea].removeprefix("\n")
            self._textarea = None


def item(**changes):
    values = dict(name="Milk", quantity=2, unit="piece", location="fridge",
                  expiry_date="2026-12-05", expiry_estimated=False)
    return {**values, **changes}


@pytest.fixture
def fake():
    return FakeGrocy()


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "p.db")


@pytest.fixture
def client(fake, store):
    return create_app(fake, store).test_client()


def preview(client, *items):
    response = client.post("/preview", data={"text": json.dumps(list(items))})
    return response, response.get_data(as_text=True)


def confirm(client, form, **changes):
    data = {**form.data, "action": "add",
            **{k.replace("_", "-"): v for k, v in changes.items()}}
    data = {k: v for k, v in data.items() if v is not None}
    response = client.post(form.action, data=data)
    return response, response.get_data(as_text=True)


def test_paste_form(client):
    response = client.get("/")
    form = Form(response.get_data(as_text=True))
    assert response.status_code == 200 and form.action == "/preview"
    assert "text" in form.data


def test_preview_writes_nothing_and_preselects(client, fake):
    response, html = preview(client, item(), item(name="Oats", unit="Pieces"))
    form = Form(html)
    assert response.status_code == 200 and fake.writes == []
    assert form.data["include-0"] == "on"
    assert form.data["product-0"] == "1" and form.data["product-1"] == "new"
    assert form.data["unit-0"] == "2" and form.data["unit-1"] == "2"
    assert form.data["location-0"] == "5"
    assert form.data["quantity-0"] == "2" and form.data["date-0"] == "2026-12-05"
    assert "<script" not in html and 'name="viewport"' in html


def test_preview_marks_only_estimated_dates(client):
    _, html = preview(client, item())
    assert "estimated" not in html
    _, html = preview(client, item(expiry_estimated=True))
    assert "estimated" in html


@pytest.mark.parametrize("value", ["", "crate", None])
def test_blank_or_unknown_unit_and_location_are_not_defaulted(client, value):
    _, html = preview(client, item(unit=value, location=value))
    form = Form(html)
    assert form.data["unit-0"] == "" and form.data["location-0"] == ""


def test_unit_mismatch_is_flagged(client):
    _, html = preview(client, item(unit="Gram"))
    assert "differs from the product&#39;s stock unit (Piece)" in html


def test_row_errors_are_numbered_from_one(client):
    _, html = preview(client, item(), item(quantity=0))
    assert "Row 2: quantity must be a number greater than zero" in html


def test_only_bad_rows_keeps_the_text(client):
    response, html = preview(client, item(quantity=0))
    assert "Row 1: quantity" in html
    assert json.loads(Form(html).data["text"]) == [item(quantity=0)]


@pytest.mark.parametrize("text", ["\nno list here </textarea><b>", "[]"])
def test_unreadable_paste_keeps_the_text(client, text):
    html = client.post("/preview", data={"text": text}).get_data(as_text=True)
    assert 'role="alert"' in html and "<b>" not in html
    assert Form(html).data["text"] == text


@pytest.mark.parametrize("message", ["Could not connect to Grocy.", "Grocy rejected the API key."])
def test_preview_with_grocy_down_keeps_the_text(client, fake, message):
    fake.down = GrocyError(message)
    response, html = preview(client, item())
    assert response.status_code == 502 and message in html
    assert json.loads(Form(html).data["text"]) == [item()]


def test_names_are_escaped(client, fake):
    fake.stock.append({"id": 7, "name": "<script>p</script>", "qu_id_stock": 2})
    _, html = preview(client, item(name='"><script>x</script>'))
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_lone_surrogate_in_a_name_does_not_crash(client):
    response, _ = preview(client, item(name="Oat\ud800"))
    assert response.status_code == 200


def test_confirm_adds_edited_values(client, fake):
    _, html = preview(client, item(), item(name="Oats"), item(name="Salt"))
    response, html = confirm(client, Form(html), quantity_0="3", date_0="",
                             include_2=None)
    assert response.status_code == 200
    assert fake.writes == [("add", 1, 3.0, "2999-12-31", 5), ("create", "Oats"),
                           ("add", 100, 2.0, "2026-12-05", 5)]
    assert "added" in html and "skipped" in html


def test_second_confirm_adds_once_and_shows_saved_statuses(client, fake):
    _, html = preview(client, item())
    form = Form(html)
    confirm(client, form)
    fake.down = GrocyError("down")
    _, html = confirm(client, form)
    assert "already imported" in html and "Added." in html
    assert len(fake.writes) == 1


@pytest.mark.parametrize("changes, message", [
    ({"unit_0": ""}, "Choose a unit"),
    ({"unit_0": "abc"}, "Choose a unit"),
    ({"location_0": ""}, "Choose a location"),
    ({"location_0": None}, "Choose a location"),
    ({"product_0": None}, "product does not exist"),
    ({"unit_0": "3"}, "stock unit"),
    ({"quantity_0": "two"}, "quantity must be"),
    ({"quantity_0": "inf"}, "quantity must be"),
    ({"date_0": "5/12/2026"}, "YYYY-MM-DD"),
])
def test_invalid_row_writes_nothing_and_can_be_corrected(client, fake, changes, message):
    _, html = preview(client, item(), item(name="Oats"))
    first = Form(html)
    response, html = confirm(client, first, name_1="Rolled oats", **changes)
    assert response.status_code == 422 and fake.writes == []
    assert message in html
    again = Form(html)
    assert again.action == first.action and again.data["name-1"] == "Rolled oats"
    for key, value in changes.items():
        if key.startswith(("quantity", "date")):
            assert again.data[key.replace("_", "-")] == value
    confirm(client, first)
    assert len(fake.writes) == 3


def test_nothing_selected_does_not_use_up_the_batch(client, fake):
    _, html = preview(client, item())
    form = Form(html)
    response, html = confirm(client, form, include_0=None)
    assert response.status_code == 422 and "Select at least one row" in html
    assert "include-0" not in Form(html).data
    confirm(client, form)
    assert len(fake.writes) == 1


def test_confirm_with_grocy_down_keeps_edits_for_retry(client, fake):
    _, html = preview(client, item(), item(name="Oats"))
    fake.down = GrocyError("Grocy rejected the API key.")
    response, html = confirm(client, Form(html), name_1="Rolled <oats>",
                             quantity_0="7", include_0=None)
    assert response.status_code == 502 and "Grocy rejected the API key." in html
    assert "this attempt" in html and fake.writes == []
    kept = Form(html)
    assert kept.data["name-1"] == "Rolled <oats>" and kept.data["quantity-0"] == "7"
    assert "include-0" not in kept.data and kept.data["include-1"] == "on"
    assert kept.data["product-0"] == "1" and kept.data["product-1"] == "new"
    assert kept.data["unit-1"] == "2" and kept.data["location-1"] == "5"
    fake.down = None
    confirm(client, kept)
    assert fake.writes == [("create", "Rolled <oats>"), ("add", 100, 2.0, "2026-12-05", 5)]


def test_grocy_failing_inside_the_import_keeps_edits(client, fake, monkeypatch):
    _, html = preview(client, item())

    def fail(*args):
        raise GrocyError("Could not connect to Grocy.")

    monkeypatch.setattr(web, "run_import", fail)
    response, html = confirm(client, Form(html), quantity_0="7")
    assert response.status_code == 502 and Form(html).data["quantity-0"] == "7"


def test_claimed_batch_with_grocy_down_does_not_say_never_imported(client, fake, store):
    _, html = preview(client, item())
    form = Form(html)
    batch = form.action.rsplit("/", 1)[1]
    store.claim(batch)
    store.set_result(batch, 0, "unknown", "Import started; check Grocy.")
    fake.down = GrocyError("down")
    _, html = confirm(client, form)
    assert "already imported" in html and "unknown, check Grocy" in html
    assert "Nothing was added" not in html


def test_claimed_batch_without_results_shows_pending(client, fake, store):
    _, html = preview(client, item())
    form = Form(html)
    store.claim(form.action.rsplit("/", 1)[1])
    _, html = confirm(client, form)
    assert "already imported" in html and "pending, check Grocy" in html
    assert "not added" not in html.lower() and fake.writes == []


def test_unknown_result_is_displayed(client, fake):
    fake.fail_add = GrocyUnknown("timed out")
    _, html = preview(client, item())
    _, html = confirm(client, Form(html))
    assert "unknown, check Grocy" in html


@pytest.mark.parametrize("down", [None, GrocyError("down")])
def test_unknown_batch_is_not_found(client, fake, down):
    fake.down = down
    response = client.post("/confirm/nope", data={})
    html = response.get_data(as_text=True)
    assert response.status_code == 404 and "not found" in html
    assert "already imported" not in html


@pytest.mark.parametrize("origin", [
    "http://evil.example", "null", "http://localhost:81", "http://localhost.evil.example", "",
    "http://[bad",
])
def test_foreign_origin_is_refused(client, fake, store, origin):
    _, html = preview(client, item())
    form = Form(html)
    headers = {"Origin": origin}
    assert client.post(form.action, data=form.data, headers=headers).status_code == 403
    assert client.post("/preview", data={"text": "[]"}, headers=headers).status_code == 403
    assert fake.writes == []


@pytest.mark.parametrize("base, origin", [
    ("http://localhost", "http://localhost"),
    ("http://192.0.2.5:9285", "http://192.0.2.5:9285"),
    ("http://Pantry.local:9285", "http://pantry.local:9285"),
])
def test_same_origin_is_allowed(client, base, origin):
    response = client.post("/preview", base_url=base, headers={"Origin": origin},
                           data={"text": json.dumps([item()])})
    assert response.status_code == 200


def test_paste_over_one_megabyte_is_refused(client):
    response = client.post("/preview", data={"text": "x" * (1024 * 1024)})
    assert response.status_code == 413 and "too large" in response.get_data(as_text=True)


def test_large_paste_under_the_limit_is_read(client):
    response = client.post("/preview", data={"text": json.dumps([item()]) + "x" * 900_000})
    assert response.status_code == 200


@pytest.mark.parametrize("multipart", [False, True])
def test_two_hundred_rows_confirm(client, fake, multipart):
    _, html = preview(client, *[item() for _ in range(200)])
    form = Form(html)
    kwargs = {"content_type": "multipart/form-data"} if multipart else {}
    data = {**form.data, "action": "add"}
    assert client.post(form.action, data=data, **kwargs).status_code == 200
    assert len(fake.writes) == 200


def test_from_env(monkeypatch, tmp_path):
    seen = {}

    def grocy(url, key):
        seen.update(url=url, key=key)
        fake = FakeGrocy()
        fake.down = GrocyError("Grocy rejected the API key.")
        return fake

    monkeypatch.setattr(web, "Grocy", grocy)
    monkeypatch.setenv("GROCY_URL", "http://grocy")
    monkeypatch.setenv("GROCY_API_KEY", "s3cret-key")
    monkeypatch.setenv("PANTRY_DB", str(tmp_path / "new" / "dir" / "p.db"))
    client = from_env().test_client()
    assert seen == {"url": "http://grocy", "key": "s3cret-key"}
    assert (tmp_path / "new" / "dir" / "p.db").exists()
    _, html = preview(client, item())
    assert "s3cret-key" not in html


def test_from_env_default_database_path(monkeypatch):
    paths, made = [], []
    monkeypatch.delenv("PANTRY_DB", raising=False)
    monkeypatch.setattr(web, "Store", paths.append)
    monkeypatch.setattr(web.os, "makedirs", lambda p, exist_ok: made.append(p))
    from_env()
    assert paths == ["/data/pantry.db"] and made == ["/data"]


def test_implicit_submission_presses_a_button_that_does_not_add(client):
    _, html = preview(client, item())
    buttons = re.findall(r"<button[^>]*>", html)
    assert 'value="check"' in buttons[0] and 'name="action"' in buttons[0]
    assert 'type="submit"' in buttons[0] and "display:none" not in html.replace(" ", "")
    assert [b for b in buttons if 'value="add"' in b] == buttons[1:]
    assert len(buttons) == 2 and 'type="image"' not in html


@pytest.mark.parametrize("action", ["check", None, "", "ADD"])
def test_only_the_add_action_writes_or_claims(client, fake, store, action):
    _, html = preview(client, item(), item(name="Oats"))
    form = Form(html)
    response, html = confirm(client, form, action=action, name_1="Rolled oats",
                             quantity_0="7")
    assert response.status_code == 200 and fake.writes == []
    assert "Nothing has been added by this attempt" in html
    again = Form(html)
    assert again.action == form.action
    assert again.data["name-1"] == "Rolled oats" and again.data["quantity-0"] == "7"
    assert store.claim(form.action.rsplit("/", 1)[1]) is True


def test_check_shows_notes_for_edited_rows(client, fake):
    _, html = preview(client, item())
    response, html = confirm(client, Form(html), action="check", quantity_0="two",
                             unit_0="3")
    assert response.status_code == 200 and fake.writes == []
    assert "quantity must be" in html and "stock unit (Piece)" in html
    assert Form(html).data["quantity-0"] == "two"


def mixed(client):
    """Preview a list whose second of three rows cannot be read."""
    _, html = preview(client, item(), item(quantity=0), item(name="Oats"))
    return html


NOT_READ = "Row 2: quantity must be a number greater than zero"


@pytest.mark.parametrize("changes, status", [
    ({"action": "check"}, 200),
    ({"include_0": None, "include_1": None}, 422),
    ({"unit_0": ""}, 422),
])
def test_unreadable_rows_stay_on_every_preview(client, changes, status):
    html = mixed(client)
    assert NOT_READ in html
    response, html = confirm(client, Form(html), **changes)
    assert response.status_code == status and NOT_READ in html


def test_unreadable_rows_stay_when_grocy_fails(client, fake):
    form = Form(mixed(client))
    fake.down = GrocyError("down")
    response, html = confirm(client, form)
    assert response.status_code == 502 and NOT_READ in html


def test_result_and_repeat_pages_list_unreadable_rows(client):
    form = Form(mixed(client))
    for status in (200, 409):
        response, html = confirm(client, form)
        assert response.status_code == status and f"Not read: {NOT_READ}" in html


def test_result_page_without_unreadable_rows(client):
    _, html = preview(client, item())
    _, html = confirm(client, Form(html))
    assert "Not read" not in html


def test_rows_are_numbered_by_pasted_position(client):
    html = mixed(client)
    assert re.findall(r"<legend>(.*?)</legend>", html) == ["Row 1", "Row 3"]
    form = Form(html)
    for _ in range(2):  # the result page, then the already-imported page
        _, html = confirm(client, form)
        assert "Row 1: <strong>Milk</strong>: added" in html
        assert "Row 3: <strong>Oats</strong>: added" in html


def test_empty_date_previews_as_blank(client):
    _, html = preview(client, item(expiry_date="", expiry_estimated=True))
    assert Form(html).data["date-0"] == "" and "estimated</strong>" not in html


@pytest.mark.parametrize("active", [0, "0"])
def test_inactive_product_is_not_offered_or_matched(client, fake, store, active):
    fake.stock[0]["active"] = active
    store.remember("Milk", 1)
    _, html = preview(client, item())
    form = Form(html)
    assert form.options["product-0"] == ["new"] and form.data["product-0"] == "new"
    _, html = confirm(client, form, action="check")
    assert "inactive product" in html and Form(html).options["product-0"] == ["new"]


def test_result_page_needs_no_database_reads_after_the_import(client, store, monkeypatch):
    form = Form(mixed(client))
    real = web.run_import

    def run_then_break(*args):
        results = real(*args)

        def broken(*_):
            raise OSError("disk")

        for name in ("rows", "row_errors", "results"):
            monkeypatch.setattr(store, name, broken)
        return results

    monkeypatch.setattr(web, "run_import", run_then_break)
    response, html = confirm(client, form)
    assert response.status_code == 200 and f"Not read: {NOT_READ}" in html
    assert "Row 3: <strong>Oats</strong>: added" in html


def test_public_host_name_is_refused(tmp_path):
    client = create_app(FakeGrocy(), Store(tmp_path / "p.db")).test_client()
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 421


def test_pages_use_no_inline_code(tmp_path):
    client = create_app(FakeGrocy(), Store(tmp_path / "p.db")).test_client()
    reply = client.get("/")
    assert "default-src 'self'" in reply.headers["Content-Security-Policy"]
    assert "<style" not in reply.text and "style=" not in reply.text
    assert client.get("/static/pantry.css").status_code == 200


@pytest.mark.parametrize("template", ["paste.html", "preview.html", "result.html"])
def test_pages_link_the_logo(tmp_path, template):
    app = create_app(FakeGrocy(), Store(str(tmp_path / "icon.db")))
    with app.test_request_context():
        page = app.jinja_env.get_template(template).render(batch_id="x", rows=[], results=[])
    assert "/static/icon.svg" in page
    reply = app.test_client().get("/static/icon.svg")
    assert reply.status_code == 200 and reply.content_type.startswith("image/svg+xml")
