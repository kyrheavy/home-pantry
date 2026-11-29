"""Talk to Grocy's REST API."""

import requests
from urllib3.exceptions import NewConnectionError

# Same error rules as importer/app/grocy.py.


class GrocyError(Exception):
    """The request failed, and a write did not happen."""


class GrocyUnknown(Exception):
    """A write was sent, but whether Grocy performed it is unknown."""


class Grocy:
    """No request is retried. Error messages never contain the API key."""

    def __init__(self, url: str, api_key: str, timeout: float = 8):
        self._url = url.rstrip("/")
        self._key = api_key
        self._timeout = timeout

    def by_barcode(self, code: str) -> dict | None:
        """The product with this barcode, or None only if Grocy says there is none."""
        try:
            reply = self._request("GET", f"/api/stock/products/by-barcode/{code}")
        except GrocyError as error:
            if "No product with barcode" in str(error):
                return None
            raise
        try:
            product = reply["product"]
            return {
                "id": _id(product["id"]),
                "name": str(product["name"]),
                "stock": float(reply.get("stock_amount") or 0),
                "unit": str(reply["quantity_unit_stock"]["name"]),
                "default_days": int(product.get("default_best_before_days") or 0),
                "blocked": _blocked(reply, product),
            }
        except (KeyError, TypeError, ValueError, AttributeError):
            raise GrocyError("Grocy sent an unreadable product.") from None

    def products(self) -> list[dict]:
        return self._objects("products")

    def locations(self) -> list[dict]:
        return self._objects("locations")

    def units(self) -> list[dict]:
        return self._objects("quantity_units")

    def create_product(self, name: str, location_id: int, unit_id: int, default_days: int) -> int:
        reply = self._request(
            "POST",
            "/api/objects/products",
            {
                "name": name,
                "location_id": location_id,
                "qu_id_purchase": unit_id,
                "qu_id_stock": unit_id,
                "default_best_before_days": default_days,
            },
        )
        try:
            return _id(reply["created_object_id"])
        except (KeyError, TypeError, ValueError):
            raise GrocyUnknown("Grocy did not return the new product's id.") from None

    def link_barcode(self, product_id: int, code: str) -> None:
        self._request(
            "POST", "/api/objects/product_barcodes", {"product_id": product_id, "barcode": code}
        )

    def add(self, product_id: int, amount: float, best_before: str) -> None:
        self._request(
            "POST",
            f"/api/stock/products/{product_id}/add",
            {"amount": amount, "best_before_date": best_before, "transaction_type": "purchase"},
        )

    def consume(self, product_id: int, amount: float) -> None:
        self._request(
            "POST",
            f"/api/stock/products/{product_id}/consume",
            {"amount": amount, "transaction_type": "consume", "spoiled": False},
        )

    def _objects(self, entity: str) -> list[dict]:
        """Return the objects, with ids as int (some Grocy versions send text)."""
        reply = self._request("GET", f"/api/objects/{entity}")
        try:
            if not isinstance(reply, list):
                raise TypeError
            found = [{**item, "id": _id(item["id"])} for item in reply]
            for item in found:
                if entity == "products":
                    item["qu_id_stock"] = _id(item["qu_id_stock"])
                    if not isinstance(item["name"], str):
                        raise TypeError
        except (KeyError, TypeError, ValueError):
            raise GrocyError(f"Grocy sent an unreadable list of {entity}.") from None
        return found

    def _request(self, method: str, path: str, payload: dict | None = None):
        """Return the decoded JSON reply.

        Raise GrocyUnknown only for a write that Grocy may have performed.
        Causes are dropped (from None) because some of them quote the API key.
        """
        unclear = GrocyError if method == "GET" else GrocyUnknown
        try:
            response = requests.request(
                method,
                self._url + path,
                headers={"GROCY-API-KEY": self._key},
                json=payload,
                timeout=self._timeout,
                # A redirect could carry the key to another host.
                allow_redirects=False,
            )
        except requests.RequestException as error:
            if _never_sent(error):
                raise GrocyError(
                    "Could not connect to Grocy. Check its address and API key."
                ) from None
            raise unclear("The connection to Grocy failed or timed out.") from None
        except ValueError:
            # An address or key that cannot be encoded fails before sending.
            raise GrocyError(
                "Could not send to Grocy. Check its address and API key."
            ) from None

        status = response.status_code
        if status in (401, 403):
            raise GrocyError("Grocy rejected the API key.")
        if 400 <= status < 500:
            raise GrocyError(f"Grocy refused the request ({status}){self._reason(response)}")
        if not 200 <= status < 300:
            raise unclear(f"Grocy replied with status {status}.")
        try:
            return response.json()
        except (ValueError, RecursionError):
            raise unclear("Grocy sent an unreadable reply.") from None

    def _reason(self, response) -> str:
        try:
            reason = str(response.json()["error_message"])
        except (ValueError, KeyError, TypeError, RecursionError):
            return "."
        if self._key:
            reason = reason.replace(self._key, "[API key]")
        return f": {reason[:200]}"


def _blocked(reply: dict, product: dict) -> str | None:
    """Why simple add and use would be wrong for this product, if they would."""
    on = lambda value: str(value) in ("1", "True")
    if on(product.get("enable_tare_weight_handling")):
        return "tare"
    if on(reply.get("is_aggregated_amount")) or on(product.get("no_own_stock")):
        return "parent"
    return None


def _never_sent(error: requests.RequestException) -> bool:
    """True only when it is certain that Grocy did not receive the request."""
    unusable = (
        requests.ConnectTimeout,
        requests.exceptions.InvalidURL,
        requests.exceptions.InvalidSchema,
        requests.exceptions.MissingSchema,
        requests.exceptions.InvalidHeader,
    )
    if isinstance(error, unusable):
        return True
    # requests wraps urllib3's error, which says why the connection failed.
    cause = error.args[0] if error.args else None
    return isinstance(getattr(cause, "reason", None), NewConnectionError)


def _id(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise TypeError("not an id")
    return int(value)
