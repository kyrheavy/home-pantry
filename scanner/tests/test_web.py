import base64
import logging
import re

import pytest

from app.grocy import Grocy
from app.service import Service
from app.web import create_app
from fakes import CODE, NEW, FakeGrocy

ACT = {"token": "t", "barcode": CODE, "action": "add", "quantity": 1, "expiry": None}
CREATE = {"token": "c", "barcode": NEW, "quantity": 1, "expiry": "", "name": "Beans",
          "location_id": 2, "unit_id": 3, "default_days": 0}


@pytest.fixture
def fake():
    return FakeGrocy()


@pytest.fixture
def client(fake):
    return create_app(Service(fake, lambda code: "")).test_client()


def test_item(client):
    assert client.get(f"/api/item?barcode={CODE}").json["known"] is True


def test_item_bad_code(client):
    assert client.get("/api/item?barcode=123").status_code == 400


def test_item_grocy_down(client, fake):
    fake.fail_once("by_barcode")
    reply = client.get(f"/api/item?barcode={NEW}")
    assert reply.status_code == 502 and reply.json["status"] == "failed" and "known" not in reply.json


def test_act_and_create(client, fake):
    assert client.post("/api/act", json=ACT).json["status"] == "ok"
    assert client.post("/api/create", json=CREATE).json["status"] == "ok"
    assert len(fake.added) == 2


@pytest.mark.parametrize("path,body", [
    ("/api/act", {**ACT, "quantity": q}) for q in (0, -1, "1", True, None, 1e12)
] + [("/api/act", {**ACT, "quantity": float("inf")}),
     ("/api/act", {**ACT, "action": "x"}), ("/api/act", {**ACT, "action": []}),
     ("/api/act", {**ACT, "barcode": "012000171766"}), ("/api/act", {**ACT, "token": ""}),
     ("/api/act", {**ACT, "expiry": "2026-02-30"}), ("/api/act", {**ACT, "expiry": "20260201"}),
     ("/api/act", []), ("/api/create", {**CREATE, "location_id": "2"}),
     ("/api/create", {**CREATE, "default_days": -2}), ("/api/create", {**CREATE, "name": 5}),
     ("/api/create", {**CREATE, "product_id": True})])
def test_invalid_is_400_with_no_write(client, fake, path, body):
    assert client.post(path, json=body).status_code == 400
    assert fake.added == [] and fake.created == [] and fake.linked == []


def test_foreign_origin_is_403(client, fake):
    reply = client.post("/api/act", json=ACT, headers={"Origin": "https://evil.example"})
    assert reply.status_code == 403 and fake.added == []


def test_key_never_leaks(http, caplog):
    caplog.set_level(logging.DEBUG)
    http.reply(f"GET /api/stock/products/by-barcode/{CODE}", {"error_message": "bad SECRETKEY123"}, 400)
    client = create_app(Service(Grocy(http.url, "SECRETKEY123"), lambda c: "")).test_client()
    texts = [client.get("/").text, client.get(f"/api/item?barcode={CODE}").text,
             client.post("/api/act", json=ACT).text]
    assert all("SECRETKEY123" not in t for t in texts + [caplog.text])


@pytest.mark.parametrize("host,status", [
    ("localhost", 200), ("127.0.0.1:9286", 200), ("192.0.2.10:9286", 200), ("[::1]", 200),
    ("pantry.local", 200), ("pantry.lan", 200), ("pantry", 200),
    ("evil.example", 421), ("192.0.2.10.evil.example", 421),
])
def test_only_home_network_names_are_served(client, host, status):
    assert client.get("/", headers={"Host": host}).status_code == status


def test_extra_host_can_be_allowed(fake, monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", "pantry.example.org")
    client = create_app(Service(fake, lambda c: "")).test_client()
    assert client.get("/", headers={"Host": "pantry.example.org"}).status_code == 200


def test_security_headers(client):
    headers = client.get("/").headers
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "same-origin"


def test_days_limit_message(client):
    reply = client.post("/api/create", json={**CREATE, "default_days": 99999})
    assert reply.status_code == 400 and "36500" in reply.json["message"]


def test_page_has_logo(client):
    assert "/static/icon.svg" in client.get("/").text
    reply = client.get("/static/icon.svg")
    assert reply.status_code == 200 and reply.content_type.startswith("image/svg+xml")


def test_home_screen_icon_is_inside_the_page(client):
    # iOS may fail to fetch an icon from a server with a private certificate.
    reply = client.get("/")
    found = re.search(r'<link rel="apple-touch-icon" href="data:image/png;base64,([^"]+)">', reply.text)
    assert found
    assert base64.b64decode(found[1]) == client.get("/static/apple-touch-icon.png").data
    assert "img-src 'self' data:" in reply.headers["Content-Security-Policy"]
