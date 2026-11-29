import json
import socket
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from app import grocy as grocy_module
from app.grocy import Grocy, GrocyError, GrocyUnknown

KEY = "secret-key-123"


class Server:
    """A local HTTP server that records requests and sends one configured reply."""

    def __init__(self):
        self.status, self.body, self.headers = 200, b"[]", {}
        self.delay, self.drop = 0, False
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_one(self):
                length = int(self.headers.get("Content-Length", 0))
                payload = self.rfile.read(length)
                outer.requests.append(
                    (self.command, self.path, dict(self.headers),
                     json.loads(payload) if payload else None)
                )
                time.sleep(outer.delay)
                if outer.drop:
                    self.close_connection = True
                    return
                self.send_response(outer.status)
                for name, value in outer.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(outer.body)))
                self.end_headers()
                self.wfile.write(outer.body)

            do_GET = do_POST = handle_one

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.handle_error = lambda *args: None
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(
            target=self.http.serve_forever, args=(0.01,), daemon=True
        ).start()

    def reply(self, value, status=200):
        self.status, self.body = status, json.dumps(value).encode()


@pytest.fixture
def server():
    s = Server()
    yield s
    s.http.shutdown()
    s.http.server_close()


@pytest.fixture
def client(server):
    return Grocy(server.url + "/", KEY)


def closed_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}"


READS = [("products", "products"), ("locations", "locations"), ("units", "quantity_units")]
WRITES = [
    lambda g: g.create_product("Oats", 2, 3),
    lambda g: g.add_stock(7, 1.5, "2999-12-31", 2),
    lambda g: g.consume(7, 1.5),
]


@pytest.mark.parametrize("method, entity", READS)
def test_reads_send_key_and_return_the_list(server, client, method, entity):
    server.reply([{"id": "4", "name": "x", "qu_id_stock": "3"}])
    # Only products carry a stock unit that needs converting.
    stock_unit = 3 if method == "products" else "3"
    assert getattr(client, method)() == [{"id": 4, "name": "x", "qu_id_stock": stock_unit}]
    command, path, headers, _ = server.requests[0]
    assert (command, path) == ("GET", f"/api/objects/{entity}")
    assert headers["GROCY-API-KEY"] == KEY


def test_create_product_payload_and_id(server, client):
    server.reply({"created_object_id": "12"})
    assert client.create_product("Oats", 2, 3) == 12
    command, path, headers, body = server.requests[0]
    assert (command, path) == ("POST", "/api/objects/products")
    assert headers["GROCY-API-KEY"] == KEY
    assert body == {"name": "Oats", "location_id": 2, "qu_id_purchase": 3, "qu_id_stock": 3}


def test_add_stock_payload(server, client):
    server.reply([{"id": 1}])
    client.add_stock(7, 1.5, "2999-12-31", 2)
    command, path, headers, body = server.requests[0]
    assert (command, path) == ("POST", "/api/stock/products/7/add")
    assert headers["GROCY-API-KEY"] == KEY
    assert body == {
        "amount": 1.5,
        "best_before_date": "2999-12-31",
        "location_id": 2,
        "transaction_type": "purchase",
    }


def test_401_names_the_api_key_without_showing_it(server, client):
    server.reply({"error_message": f"bad key {KEY}"}, 401)
    for call in [client.products, *[lambda w=w: w(client) for w in WRITES]]:
        with pytest.raises(GrocyError) as caught:
            call()
        assert "API key" in str(caught.value)
        assert KEY not in str(caught.value)


@pytest.mark.parametrize("write", WRITES)
def test_4xx_write_is_an_error_with_grocys_reason(server, client, write):
    server.reply({"error_message": f"no such thing {KEY}"}, 400)
    with pytest.raises(GrocyError, match="no such thing") as caught:
        write(client)
    assert KEY not in str(caught.value)


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("status, body", [
    (500, b'{"error_message": "boom"}'),
    (502, b""),
    (200, b"<html>login</html>"),
    (200, b""),
    (302, b""),
])
def test_unclear_write_response_is_unknown(server, client, write, status, body):
    server.status, server.body = status, body
    server.headers = {"Location": "/elsewhere"} if status == 302 else {}
    with pytest.raises(GrocyUnknown):
        write(client)
    assert len(server.requests) == 1  # no retry, no redirect followed


@pytest.mark.parametrize("value", [[], {}, {"created_object_id": None},
                                   {"created_object_id": "x"}, {"created_object_id": True}])
def test_create_without_a_readable_id_is_unknown(server, client, value):
    server.reply(value)
    with pytest.raises(GrocyUnknown):
        client.create_product("Oats", 2, 3)


@pytest.mark.parametrize("write", WRITES)
def test_write_timeout_is_unknown(server, client, write, monkeypatch):
    assert grocy_module.TIMEOUT == 15
    monkeypatch.setattr(grocy_module, "TIMEOUT", 0.05)
    server.delay = 0.3
    with pytest.raises(GrocyUnknown):
        write(client)
    assert len(server.requests) == 1


@pytest.mark.parametrize("write", WRITES)
def test_connection_dropped_after_send_is_unknown(server, client, write):
    server.drop = True
    with pytest.raises(GrocyUnknown):
        write(client)
    assert len(server.requests) == 1


@pytest.mark.parametrize("write", WRITES)
def test_refused_connection_is_an_error(write):
    with pytest.raises(GrocyError):
        write(Grocy(closed_url(), KEY))


@pytest.mark.parametrize("write", WRITES)
def test_connect_timeout_is_an_error(write, monkeypatch):
    def timeout(*args, **kwargs):
        raise requests.ConnectTimeout()

    monkeypatch.setattr(requests, "request", timeout)
    with pytest.raises(GrocyError):
        write(Grocy("http://grocy", KEY))


@pytest.mark.parametrize("url, key", [
    ("grocy", KEY),
    ("http://", KEY),
    ("http://grocy", KEY + "\nx"),
    ("http://127.0.0.1:1", KEY + "€"),
])
def test_bad_settings_are_errors_that_hide_the_key(url, key):
    for call in [Grocy(url, key).products, lambda: Grocy(url, key).add_stock(1, 1, "2999-12-31", 1)]:
        with pytest.raises(GrocyError) as caught:
            call()
        assert KEY not in "".join(traceback.format_exception(caught.value))


def test_non_latin_key_on_a_live_server_is_hidden(server):
    with pytest.raises(GrocyError) as caught:
        Grocy(server.url, KEY + "€").add_stock(1, 1, "2999-12-31", 1)
    assert KEY not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("status, body", [
    (500, b""), (200, b"<html>"), (200, b"{}"), (200, b"[1]"), (200, b'[{"name": "x"}]'), (302, b""),
])
def test_bad_read_response_is_an_error(server, client, status, body):
    server.status, server.body = status, body
    with pytest.raises(GrocyError):
        client.products()


def test_read_timeout_is_an_error(server, client, monkeypatch):
    monkeypatch.setattr(grocy_module, "TIMEOUT", 0.05)
    server.delay = 0.3
    with pytest.raises(GrocyError):
        client.products()


def test_stock_maps_product_to_amount(server, client):
    server.reply([{"product_id": "7", "amount": "2.5"}, {"product_id": 8, "amount": 3}])
    assert client.stock() == {7: 2.5, 8: 3.0}
    assert server.requests[-1][:2] == ("GET", "/api/stock")


@pytest.mark.parametrize("body", [{}, [{"product_id": 7}], [{"product_id": 7, "amount": "x"}]])
def test_unreadable_stock_is_an_error(server, client, body):
    server.reply(body)
    with pytest.raises(GrocyError):
        client.stock()


def test_consume_payload(server, client):
    server.reply([])
    client.consume(7, 1.5)
    method, path, _, payload = server.requests[-1]
    assert (method, path) == ("POST", "/api/stock/products/7/consume")
    assert payload == {"amount": 1.5, "transaction_type": "consume", "spoiled": False}
