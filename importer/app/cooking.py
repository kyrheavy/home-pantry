"""Take a recipe's ingredients out of stock. No web code here."""

import json
import logging
import math
from dataclasses import dataclass

from app.grocy import GrocyError
from app.importing import AlreadyImported
from app.matching import is_active
from app.parsing import _find_list

KIND = "cook"

log = logging.getLogger(__name__)

PROMPT = """I cooked, or want to cook, the recipe I describe or attach. List what it takes from my kitchen.

Reply with only a JSON array. No other text.

Each entry is an object with exactly these four fields:
- "product": the name exactly as written in MY STOCK below. If I do not have the ingredient, write its ordinary name.
- "quantity": how much the recipe uses, as a number counted in that product's unit from MY STOCK. Convert if needed. Use null if you cannot tell.
- "unit": the unit exactly as written in MY STOCK. For an ingredient I do not have, any unit.
- "recipe_amount": the amount as the recipe words it, for example "1 cup".

Rules:
- One entry per ingredient. Skip water.
- If I ask what to cook, suggest a recipe from MY STOCK first and wait for me to agree before listing it.

MY STOCK:
"""


@dataclass
class Use:
    """What the user chose for one row."""

    index: int
    include: bool
    product_id: int | None
    quantity: float
    unit_id: int | None


def prompt(grocy) -> str:
    """The text to copy into ChatGPT. Raise GrocyError if Grocy cannot be read."""
    stock = grocy.stock()
    units = {u["id"]: u.get("name") for u in grocy.units()}
    lines = [
        json.dumps(
            {
                "product": p["name"],
                "in_stock": _plain(stock[p["id"]]),
                "unit": units.get(p["qu_id_stock"], "unknown"),
            },
            ensure_ascii=False,
        )
        for p in sorted(grocy.products(), key=lambda p: p["name"].casefold())
        if is_active(p) and stock.get(p["id"], 0) > 0
    ]
    return PROMPT + ("\n".join(lines) or "(nothing in stock)")


def parse_recipe(text: str) -> tuple[list[dict], list[dict]]:
    """Return (rows, errors). Raise ParseError if there is no single list."""
    rows, errors = [], []
    for position, item in enumerate(_find_list(text), 1):
        name = item.get("product") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip():
            errors.append({"position": position, "reason": "missing product"})
            continue
        rows.append(
            {
                "name": _clean(name),
                "quantity": _amount(item.get("quantity")),
                "unit": _clean(item.get("unit")),
                "recipe_amount": _clean(item.get("recipe_amount")),
                "position": position,
            }
        )
    return rows, errors


def problems(grocy, uses: list[Use]) -> dict[int, str]:
    """Return {index: reason} for ticked rows that must not be used. Writes nothing."""
    every = grocy.products()
    products = {p["id"]: p for p in every if is_active(p)}
    parents = {str(p.get("parent_product_id")) for p in every}
    stock = grocy.stock()
    found, totals = {}, {}
    for use in uses:
        if not use.include:
            continue
        product = products.get(use.product_id)
        if product is None:
            found[use.index] = "Choose a product, or untick this row."
        elif _on(product.get("enable_tare_weight_handling")):
            found[use.index] = "This product is weighed with its container. Change it in Grocy."
        elif _on(product.get("no_own_stock")) or str(use.product_id) in parents:
            found[use.index] = "This is a parent product. Change it in Grocy."
        elif not (math.isfinite(use.quantity) and use.quantity > 0):
            found[use.index] = "The amount must be a number greater than zero."
        elif use.unit_id != product["qu_id_stock"]:
            found[use.index] = "Choose the product's stock unit and convert the amount to it."
        else:
            totals.setdefault(use.product_id, []).append(use)
    for product_id, rows in totals.items():
        have = stock.get(product_id, 0)
        wanted = sum(use.quantity for use in rows)
        if wanted > have + 1e-9:
            for use in rows:
                found[use.index] = (
                    f"Only {_plain(have)} in stock; these rows use {_plain(wanted)}."
                )
    return found


def run_cook(grocy, store, batch_id: str, uses: list[Use]) -> list[dict] | None:
    """Use every ticked row once. Return None, writing nothing, if any row has a problem.

    Raise GrocyError if Grocy cannot be read, or AlreadyImported if already applied.
    """
    if problems(grocy, uses):
        return None
    rows = store.rows(batch_id)
    if not store.claim(batch_id):
        raise AlreadyImported(batch_id)
    chosen = {use.index: use for use in uses}
    results = []
    for index, row in enumerate(rows):
        use = chosen.get(index)
        if use is None or not use.include:
            status, message = "skipped", "Not selected."
        # Saved first, so a process killed mid-write leaves the row "unknown".
        elif not _save(store, batch_id, index, "unknown", "Started; check Grocy."):
            status, message = "failed", "Not used: it could not be recorded."
        else:
            status, message = _consume(grocy, use)
        _save(store, batch_id, index, status, message)
        results.append(
            {"index": index, "name": row["name"], "status": status, "message": message}
        )
    return results


def _consume(grocy, use) -> tuple[str, str]:
    try:
        grocy.consume(use.product_id, use.quantity)
    except GrocyError as error:
        return "failed", f"Not used: {error}"
    except Exception as error:
        # GrocyUnknown, or anything unexpected: the write may have happened.
        log.error("row %s: %s", use.index, type(error).__name__)
        return "unknown", "Unknown, check Grocy."
    return "used", f"Used {_plain(use.quantity)}."


def _save(store, batch_id, index, status, message) -> bool:
    try:
        store.set_result(batch_id, index, status, message)
    except Exception as error:
        log.error("row %s: result not saved (%s)", index, type(error).__name__)
        return False
    return True


def _amount(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) and number > 0 else None


def _clean(value) -> str:
    if not isinstance(value, str):
        return ""
    # Lone surrogates are allowed in JSON but not in a web page.
    return value.strip().encode("utf-8", "replace").decode("utf-8")[:200]


def _plain(number: float):
    return int(number) if float(number).is_integer() else round(number, 3)


def _on(value) -> bool:
    return str(value) in ("1", "True")
