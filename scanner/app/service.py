"""What a scan means: look it up, change stock, or create the product."""

import threading
from collections import OrderedDict
import re
from app.barcodes import variants
from app.grocy import GrocyError, GrocyUnknown

NEVER = "2999-12-31"
REMEMBERED = 500
BLOCKED = {
    "tare": "This product is weighed with its container. Change its stock in Grocy.",
    "parent": "This is a parent product. Change its stock in Grocy.",
}


class Invalid(Exception):
    """The request itself is wrong; nothing was written."""


class Service:
    def __init__(self, grocy, lookup):
        self._grocy = grocy
        self._lookup = lookup
        # One write at a time, so a repeated request waits and finds the result.
        self._lock = threading.Lock()
        self._results = OrderedDict()  # token -> reply
        self._unlinked = {}  # barcode -> id of a product created but not yet linked

    def identify(self, code: str) -> dict:
        product = self._find(code)
        if product:
            return {
                "known": True,
                "barcode": code,
                "product": {
                    "name": product["name"],
                    "stock": product["stock"],
                    "unit": product["unit"],
                    "blocked": BLOCKED.get(product["blocked"]),
                },
                # The phone turns this into a date, in its own time zone.
                "days": max(product["default_days"], 0),
            }
        products = self._active_products()
        name = self._lookup(code)
        suggested = self._unlinked.get(code)
        if suggested not in [p["id"] for p in products]:
            suggested = next((p["id"] for p in products if _same(p["name"], name)), None)
        return {
            "known": False,
            "barcode": code,
            "name": name,
            "suggested_id": suggested,
            # Offered first, but never chosen for the user.
            "similar": [p["id"] for p in products if _similar(p["name"], name)],
            "products": [
                {"id": p["id"], "name": p["name"], "days": _days(p)} for p in products
            ],
            "units": _choices(self._grocy.units()),
            "locations": _choices(self._grocy.locations()),
        }

    def act(self, token: str, code: str, action: str, quantity: float, expiry) -> dict:
        return self._once(token, lambda: self._act(code, action, quantity, expiry))

    def create(self, token: str, code: str, form: dict) -> dict:
        return self._once(token, lambda: self._create(code, form))

    def _once(self, token, work) -> dict:
        with self._lock:
            if token in self._results:
                return self._results[token]
            try:
                reply = work()
            except GrocyError as error:
                reply = _reply("failed", str(error))
            except GrocyUnknown as error:
                reply = _reply("unknown", f"{error} Unknown, check Grocy.")
            self._results[token] = reply
            while len(self._results) > REMEMBERED:
                self._results.popitem(last=False)
            return reply

    def _act(self, code, action, quantity, expiry) -> dict:
        product = self._find(code)
        if not product:
            return _reply("failed", "This barcode is not linked to a product. Scan it again.")
        if product["blocked"]:
            return _reply("failed", BLOCKED[product["blocked"]])
        name, unit, stock = product["name"], product["unit"], product["stock"]
        if action == "use":
            if quantity > stock:
                return _reply("failed", f"Only {stock:g} {unit} of {name} in stock. Nothing was changed.")
            self._grocy.consume(product["id"], quantity)
            return _reply("ok", f"Used {quantity:g} {unit} of {name}. Now {stock - quantity:g}.")
        self._grocy.add(product["id"], quantity, expiry or NEVER)
        return _reply("ok", f"Added {quantity:g} {unit} of {name}. Now {stock + quantity:g}.")

    def _create(self, code, form) -> dict:
        existing = self._find(code)
        if existing:
            return _reply("failed", f"This barcode already belongs to {existing['name']}. Scan it again.")
        everything = self._grocy.products()
        products = _active(everything)
        by_id = {p["id"]: p["name"] for p in products}
        product_id = form.get("product_id")
        name = " ".join((form.get("name") or "").split())
        create = False
        if product_id is not None:
            if product_id not in by_id:
                raise Invalid("Choose a product from the list.")
            reason = _blocked(product_id, everything)
            if reason:
                return _reply("failed", BLOCKED[reason])
        elif self._unlinked.get(code) in by_id:
            product_id = self._unlinked[code]
        else:
            if not name:
                raise Invalid("Enter a name.")
            twin = next((p for p in everything if _same(p["name"], name)), None)
            if twin and twin["id"] in by_id:
                return _reply("failed", f"A product named {twin['name']} already exists. Choose it in the list.")
            if twin:
                return _reply("failed", f"An inactive product named {twin['name']} exists. Reactivate it in Grocy.")
            if form.get("location_id") not in [x["id"] for x in self._grocy.locations()]:
                raise Invalid("Choose a location.")
            if form.get("unit_id") not in [x["id"] for x in self._grocy.units()]:
                raise Invalid("Choose a unit.")
            create = True

        done = []
        step = "Creating the product"
        try:
            if create:
                product_id = self._grocy.create_product(
                    name, form["location_id"], form["unit_id"], form.get("default_days") or 0
                )
                self._unlinked[code] = product_id
                by_id[product_id] = name
                done.append(f"created {name}")
            step = "Linking the barcode"
            self._grocy.link_barcode(product_id, code)
            self._unlinked.pop(code, None)
            done.append(f"linked the barcode to {by_id[product_id]}")
            step = "Adding the stock"
            self._grocy.add(product_id, form["quantity"], form.get("expiry") or NEVER)
        except (GrocyError, GrocyUnknown) as error:
            status = "unknown" if isinstance(error, GrocyUnknown) else "failed"
            before = f"Done: {', '.join(done)}. " if done else ""
            after = "Check Grocy, then scan this item again." if done or status == "unknown" else ""
            return _reply(status, f"{before}{step} {'is unknown' if status == 'unknown' else 'failed'}: {error} {after}".strip())
        done.append(f"added {form['quantity']:g}")
        text = ", ".join(done)
        return _reply("ok", text[0].upper() + text[1:] + ".")

    def _find(self, code):
        for spelling in variants(code):
            product = self._grocy.by_barcode(spelling)
            if product:
                return product
        return None

    def _active_products(self):
        return _active(self._grocy.products())


def _active(products):
    active = [p for p in products if str(p.get("active", 1)) != "0"]
    return sorted(active, key=lambda p: p["name"].casefold())


def _blocked(product_id, products):
    """Why plain stock changes would be wrong for this product, if they would."""
    on = lambda value: str(value) in ("1", "True")
    product = next(p for p in products if p["id"] == product_id)
    if on(product.get("enable_tare_weight_handling")):
        return "tare"
    has_children = any(str(p.get("parent_product_id")) == str(product_id) for p in products)
    if on(product.get("no_own_stock")) or has_children:
        return "parent"
    return None


def _days(product) -> int:
    try:
        return max(int(product.get("default_best_before_days") or 0), 0)
    except (TypeError, ValueError):
        return 0


def _similar(a: str, b: str) -> bool:
    """One name's words (at least two) all appear in the other."""
    first, second = (set(re.findall(r"\w+", x.casefold())) for x in (a, b))
    shorter, longer = sorted((first, second), key=len)
    return len(shorter) >= 2 and shorter <= longer


def _same(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def _choices(items):
    return [{"id": item["id"], "name": item["name"]} for item in items]


def _reply(status: str, message: str) -> dict:
    return {"status": status, "message": message}
