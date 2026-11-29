"""Add the confirmed rows of a batch to Grocy. No web code here."""

import logging
import math
import re
from dataclasses import dataclass
from datetime import date

from app.grocy import GrocyError, GrocyUnknown
from app.matching import is_active, normalize

NEVER_EXPIRES = "2999-12-31"

log = logging.getLogger(__name__)


class AlreadyImported(Exception):
    """The batch was already confirmed, or does not exist."""


@dataclass
class Decision:
    """What the user chose for one batch row. product_id None means a new name."""

    index: int
    include: bool
    name: str
    product_id: int | None
    quantity: float
    unit_id: int
    location_id: int
    expiry_date: str | None


class _Rejected(Exception):
    """The row cannot be added; the message says why."""


def run_import(grocy, store, batch_id: str, decisions: list[Decision]) -> list[dict]:
    """Add each included row once and return what happened to every row.

    The result has one {"index", "name", "status", "message"} per batch row, in
    order, then one per decision index that is not in the batch. Status is
    "added", "failed", "unknown" or "skipped".

    Raise GrocyError if Grocy cannot be read (the batch can be confirmed again),
    or AlreadyImported if the batch cannot be claimed.
    """
    rows = store.rows(batch_id)
    catalog = _Catalog(grocy)
    if not store.claim(batch_id):
        raise AlreadyImported(batch_id)

    chosen = {}
    for decision in decisions:
        # Only an int can name a row; True and 1.0 would otherwise equal 1.
        key = decision.index if type(decision.index) is int else repr(decision.index)
        chosen.setdefault(key, []).append(decision)

    results = []
    for index, row in enumerate(rows):
        pasted = row.get("name")
        found = chosen.pop(index, [])
        if not found:
            status, message = "skipped", "No choice was made for this row."
        elif len(found) > 1:
            status, message = "failed", "Not added: this row was submitted more than once."
        elif not found[0].include:
            status, message = "skipped", "Not selected."
        # Saved first, so a process killed mid-write leaves the row "unknown".
        elif not _save(store, batch_id, index, "unknown", "Import started; check Grocy."):
            status, message = "failed", "Not added: the import could not be recorded."
        else:
            status, message = _import_row(grocy, store, catalog, found[0], pasted)
        results.append(_result(index, pasted, status, message))
        _save(store, batch_id, index, status, message)

    for found in chosen.values():
        results.append(
            _result(found[0].index, found[0].name, "failed", "Not added: no such row.")
        )
    return results


def problems(grocy, decisions: list[Decision]) -> dict[int, str]:
    """Return {index: reason} for the included rows that run_import would reject.

    Writes nothing. Raise GrocyError if Grocy cannot be read.
    """
    catalog = _Catalog(grocy)
    new_units = {}
    found = {}
    for decision in decisions:
        if not decision.include:
            continue
        try:
            _check(decision, catalog)
            product_id = decision.product_id
            if product_id is None:
                product_id = catalog.ids_by_name.get(normalize(decision.name))
            if product_id is not None:
                stock_unit = catalog.stock_units[product_id]
            else:
                _check_new_name(decision.name, catalog)
                # The first row with a new name sets that product's stock unit.
                stock_unit = new_units.setdefault(
                    normalize(decision.name), decision.unit_id
                )
            _check_unit(decision.unit_id, stock_unit)
        except _Rejected as error:
            found[decision.index] = str(error)
    return found


def _check_unit(unit_id: int, stock_unit: int) -> None:
    if unit_id != stock_unit:
        raise _Rejected(
            "The unit differs from the product's stock unit. "
            "Convert the quantity to the stock unit."
        )


def _check_new_name(name: str, catalog: "_Catalog") -> None:
    if normalize(name) in catalog.inactive_names:
        raise _Rejected(
            "An inactive product in Grocy has this name. Reactivate it in Grocy "
            "or use another name."
        )


def _save(store, batch_id, index, status: str, message: str) -> bool:
    """Save a row's status. Return False, without raising, if that fails."""
    try:
        store.set_result(batch_id, index, status, message)
    except Exception as error:
        log.error("row %s: result not saved (%s)", index, type(error).__name__)
        return False
    return True


def _result(index, name, status: str, message: str) -> dict:
    return {"index": index, "name": name, "status": status, "message": message}


class _Catalog:
    """Grocy's reference data, kept current with the products this run creates."""

    def __init__(self, grocy):
        every = grocy.products()
        products = [p for p in every if is_active(p)]
        # Grocy still holds these names, so they cannot be used for new products.
        self.inactive_names = {
            normalize(p["name"]) for p in every if not is_active(p)
        }
        self.unit_ids = {unit["id"] for unit in grocy.units()}
        self.location_ids = {location["id"] for location in grocy.locations()}
        self.stock_units = {p["id"]: p["qu_id_stock"] for p in products}
        self.ids_by_name = {}
        for product in products:
            self.ids_by_name.setdefault(normalize(product["name"]), product["id"])
        # Names whose creation may or may not have happened.
        self.uncertain = set()

    def add(self, name: str, product_id: int, unit_id: int) -> None:
        self.ids_by_name[normalize(name)] = product_id
        self.stock_units[product_id] = unit_id


def _import_row(grocy, store, catalog, decision, pasted) -> tuple[str, str]:
    """Return the row's status and message. Never raise: other rows must go on."""
    writing = False
    created = ""
    try:
        best_before = _check(decision, catalog)
        product_id = decision.product_id
        if product_id is None:
            product_id = catalog.ids_by_name.get(normalize(decision.name))
        if product_id is not None:
            _check_unit(decision.unit_id, catalog.stock_units[product_id])
        else:
            _check_new_name(decision.name, catalog)
            key = normalize(decision.name)
            if key in catalog.uncertain:
                return "unknown", (
                    "Stock not added: it is unclear whether this product was "
                    "created, so check Grocy."
                )
            name = " ".join(decision.name.split())
            writing = True
            try:
                product_id = grocy.create_product(
                    name, decision.location_id, decision.unit_id
                )
            except GrocyError:
                raise
            except Exception:
                catalog.uncertain.add(key)
                raise
            writing = False
            catalog.add(name, product_id, decision.unit_id)
            created = "The product was created. "
        writing = True
        grocy.add_stock(
            product_id, decision.quantity, best_before, decision.location_id
        )
    except _Rejected as error:
        return "failed", f"Not added: {error}"
    except GrocyError as error:
        return "failed", f"{created}Stock not added: {error}"
    except GrocyUnknown as error:
        return "unknown", f"{created}Unknown, check Grocy: {error}"
    except Exception as error:
        # Only the type is logged: the text of an unexpected error is not vetted.
        log.error("row %s: unexpected %s", decision.index, type(error).__name__)
        if writing:
            return "unknown", f"{created}Unknown, check Grocy: unexpected error."
        return "failed", f"{created}Stock not added: unexpected error."

    try:
        if isinstance(pasted, str) and normalize(pasted):
            store.remember(pasted, product_id)
    except Exception as error:
        log.error("row %s: match not saved (%s)", decision.index, type(error).__name__)
        return "added", "Added, but the name match could not be saved."
    return "added", "Added."


def _check(decision: Decision, catalog: _Catalog) -> str:
    """Validate web form values and return the best-before date to send."""
    quantity = decision.quantity
    try:
        valid = (
            type(quantity) in (int, float)
            and math.isfinite(quantity)
            and quantity > 0
        )
    except OverflowError:
        valid = False
    if not valid:
        raise _Rejected("The quantity must be a number greater than zero.")
    if not _known(decision.unit_id, catalog.unit_ids):
        raise _Rejected("Choose a unit that exists in Grocy.")
    if not _known(decision.location_id, catalog.location_ids):
        raise _Rejected("Choose a location that exists in Grocy.")
    if decision.product_id is None:
        if not isinstance(decision.name, str) or not decision.name.strip():
            raise _Rejected("A new product needs a name.")
    elif not _known(decision.product_id, catalog.stock_units):
        raise _Rejected("The chosen product does not exist in Grocy.")

    expiry = decision.expiry_date
    if expiry is None or expiry == "":
        return NEVER_EXPIRES
    # fromisoformat also accepts forms such as 20261205, so check the shape first.
    if isinstance(expiry, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", expiry):
        try:
            date.fromisoformat(expiry)
            return expiry
        except ValueError:
            pass
    raise _Rejected("The date must be a real date as YYYY-MM-DD, or blank.")


def _known(value, ids) -> bool:
    return type(value) is int and value in ids
