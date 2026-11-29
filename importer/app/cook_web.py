"""The Cooked pages: copy the prompt, paste the reply, review, use from stock."""

import math

from flask import render_template, request

from app.cooking import KIND, Use, parse_recipe, problems, prompt, run_cook
from app.grocy import GrocyError
from app.importing import AlreadyImported
from app.matching import is_active, suggest
from app.parsing import ParseError

LABELS = {
    "used": "used",
    "failed": "failed",
    "skipped": "skipped",
    "unknown": "unknown, check Grocy",
    "pending": "pending, check Grocy",
}
KEPT = "Previous choice (Grocy unavailable)"


def register(app, grocy, store) -> None:
    def cook_page(status=200, text="", error=None, row_errors=()):
        try:
            copy = prompt(grocy)
        except GrocyError as failure:
            copy, error, status = None, error or str(failure), 502 if status == 200 else status
        page = render_template(
            "cook.html", prompt=copy, text=text, error=error, row_errors=row_errors
        )
        return page, status

    @app.get("/cook")
    def cook():
        return cook_page()

    @app.post("/cook/preview")
    def cook_preview():
        text = request.form.get("text", "")
        try:
            rows, row_errors = parse_recipe(text)
        except ParseError as error:
            return cook_page(422, text, str(error))
        if not rows:
            return cook_page(422, text, "No ingredients found.", row_errors)
        try:
            catalog = _catalog()
            values = _suggested(rows, catalog)
            found = problems(grocy, [_use(i, {**v, "include": True}) for i, v in enumerate(values)])
        except GrocyError as error:
            return cook_page(502, text, f"{error} Your text is kept below.", row_errors)
        for index, value in enumerate(values):
            value["include"] = index not in found
        batch_id = store.create_batch([{**row, "kind": KIND} for row in rows], row_errors)
        return review(batch_id, rows, values, catalog, found)

    @app.post("/cook/confirm/<batch_id>")
    def cook_confirm(batch_id):
        rows = store.rows(batch_id)
        if not rows or rows[0].get("kind") != KIND:
            return render_template("cook_result.html", missing=True), 404
        if _started(store.results(batch_id)):
            return repeated(batch_id)
        values = [_submitted(index) for index in range(len(rows))]
        uses = [_use(index, value) for index, value in enumerate(values)]
        try:
            found = problems(grocy, uses)
            # Only the "Use from stock" button may write or claim the batch.
            if request.form.get("action") != "use":
                return review(batch_id, rows, values, _catalog(), found,
                              "Checked. Nothing has been changed.")
            if not any(use.include for use in uses):
                return review(batch_id, rows, values, _catalog(), found,
                              "Tick at least one row."), 422
            results = None if found else run_cook(grocy, store, batch_id, uses)
            if results is None:
                return review(batch_id, rows, values, _catalog(), problems(grocy, uses),
                              "Nothing was used. Correct the marked rows, or untick them."), 422
        except AlreadyImported:
            return repeated(batch_id)
        except GrocyError as error:
            if _started(store.results(batch_id)):
                return repeated(batch_id)
            return review(batch_id, rows, values, None, {},
                          f"{error} Nothing was used by this attempt. Your edits are kept."), 502
        return render_template("cook_result.html", results=results, labels=LABELS)

    def repeated(batch_id):
        page = render_template(
            "cook_result.html", results=store.results(batch_id), repeated=True, labels=LABELS
        )
        return page, 409

    def _catalog() -> dict:
        return {
            "products": sorted(
                (p for p in grocy.products() if is_active(p)),
                key=lambda p: p["name"].casefold(),
            ),
            "units": {str(u["id"]): str(u.get("name") or u["id"]) for u in grocy.units()},
            "plurals": {str(u["id"]): u.get("name_plural") for u in grocy.units()},
            "stock": grocy.stock(),
        }

    def _suggested(rows, catalog) -> list[dict]:
        aliases = store.aliases()
        names = {}
        for key, name in catalog["units"].items():
            for spelling in (name, catalog["plurals"].get(key)):
                if spelling:
                    names[spelling.casefold()] = key
        values = []
        for row in rows:
            product = suggest(row["name"], catalog["products"], aliases)
            values.append({
                "product": "" if product is None else str(product),
                "quantity": _number(row["quantity"]),
                "unit": names.get(row["unit"].casefold(), ""),
            })
        return values

    def review(batch_id, rows, values, catalog, found, error=None):
        shown = []
        for index, (row, value) in enumerate(zip(rows, values)):
            if catalog is None:
                products = [(value["product"], KEPT)] if value["product"] else []
                units = [(value["unit"], KEPT)] if value["unit"] else []
                have = None
            else:
                units = list(catalog["units"].items())
                products = []
                have = None
                for product in catalog["products"]:
                    key = str(product["id"])
                    unit = catalog["units"].get(str(product["qu_id_stock"]), "unknown")
                    amount = _number(catalog["stock"].get(product["id"], 0))
                    products.append((key, f"{product['name']} ({amount} {unit})"))
                    if key == value["product"]:
                        have = f"In stock: {amount} {unit}"
            shown.append({
                **row, **value, "index": index, "products": products, "units": units,
                "have": have, "note": found.get(index),
            })
        return render_template(
            "cook_preview.html", batch_id=batch_id, rows=shown, error=error,
            row_errors=store.row_errors(batch_id),
        )


def _submitted(index) -> dict:
    values = {f: request.form.get(f"{f}-{index}", "") for f in ("product", "quantity", "unit")}
    return {"include": f"include-{index}" in request.form, **values}


def _use(index, value) -> Use:
    """Convert form text. Unreadable values become ones that are always rejected."""
    try:
        quantity = float(value["quantity"])
    except ValueError:
        quantity = math.nan
    return Use(index, value["include"], _int(value["product"]), quantity, _int(value["unit"]))


def _int(text):
    try:
        return int(text)
    except ValueError:
        return None


def _number(value) -> str:
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() and value < 1e15 else str(round(value, 3))


def _started(results) -> bool:
    return any(result["status"] != "pending" for result in results)
