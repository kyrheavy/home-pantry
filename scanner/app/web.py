"""The scan page and its API."""

import math
import os
import re
from datetime import date

from flask import Flask, jsonify, request

from app.barcodes import valid
from app.grocy import Grocy, GrocyError, GrocyUnknown
from app.guard import protect
from app.lookup import lookup
from app.service import Invalid, Service

MAX_QUANTITY = 100000
MAX_DAYS = 36500


def from_env() -> Flask:
    """Build the app from environment variables, for gunicorn."""
    grocy = Grocy(os.environ.get("GROCY_URL", ""), os.environ.get("GROCY_API_KEY", ""))
    return create_app(Service(grocy, lookup))


def create_app(service) -> Flask:
    app = Flask(__name__, static_url_path="/static")
    app.config["MAX_CONTENT_LENGTH"] = 4096

    protect(app)

    @app.errorhandler(Invalid)
    def invalid(error):
        return jsonify(status="failed", message=str(error)), 400

    @app.get("/")
    def page():
        return app.send_static_file("index.html")

    @app.get("/api/item")
    def item():
        code = _barcode(request.args.get("barcode"))
        try:
            return jsonify(service.identify(code))
        except (GrocyError, GrocyUnknown) as error:
            return jsonify(status="failed", message=str(error)), 502

    @app.post("/api/act")
    def act():
        body = _body()
        action = body.get("action")
        if action not in ("add", "use"):
            raise Invalid("Choose Add or Use.")
        return jsonify(service.act(
            _token(body), _barcode(body.get("barcode")), action,
            _quantity(body), _expiry(body),
        ))

    @app.post("/api/create")
    def create():
        body = _body()
        name = body.get("name")
        if name is not None and (not isinstance(name, str) or len(name) > 200):
            raise Invalid("The name is not usable.")
        days = _whole(body, "default_days")
        if days is not None and not 0 <= days <= MAX_DAYS:
            raise Invalid(f"Days must be 0 to {MAX_DAYS}.")
        form = {
            "name": name,
            "product_id": _whole(body, "product_id"),
            "location_id": _whole(body, "location_id"),
            "unit_id": _whole(body, "unit_id"),
            "default_days": days,
            "quantity": _quantity(body),
            "expiry": _expiry(body),
        }
        return jsonify(service.create(_token(body), _barcode(body.get("barcode")), form))

    return app


def _body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise Invalid("Invalid request.")
    return body


def _barcode(code) -> str:
    if not isinstance(code, str) or not valid(code):
        raise Invalid("Not a valid UPC or EAN barcode.")
    return code


def _token(body) -> str:
    token = body.get("token")
    if not isinstance(token, str) or not 0 < len(token) <= 100:
        raise Invalid("Invalid request.")
    return token


def _quantity(body) -> float:
    value = body.get("quantity")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Invalid("Enter a quantity.")
    if not (0 < value <= MAX_QUANTITY and math.isfinite(value)):
        raise Invalid("Quantity must be above 0.")
    return value


def _expiry(body):
    value = body.get("expiry")
    if value is None or value == "":
        return None
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        date.fromisoformat(value)
    except (TypeError, ValueError):
        raise Invalid("The expiry date is not valid.") from None
    return value


def _whole(body, key):
    value = body.get(key)
    if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
        raise Invalid("Invalid request.")
    return value
