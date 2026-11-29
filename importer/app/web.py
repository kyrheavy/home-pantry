"""The web pages: paste a list, review it, confirm it."""

import math
import os
from dataclasses import asdict

from flask import Flask, render_template, request

from app import cook_web
from app.cooking import KIND as COOK
from app.grocy import Grocy, GrocyError
from app.guard import protect
from app.importing import AlreadyImported, Decision, problems, run_import
from app.matching import is_active, normalize, suggest
from app.parsing import ParseError, parse
from app.store import Store

DEFAULT_DB = "/data/pantry.db"
MAX_BYTES = 1024 * 1024
NEW = "new"  # product choice "Create new"
STATUS_LABELS = {
    "added": "added",
    "failed": "failed",
    "skipped": "skipped",
    "unknown": "unknown, check Grocy",
    "pending": "pending, check Grocy",
}


def from_env() -> Flask:
    """Build the app from environment variables, for gunicorn."""
    path = os.environ.get("PANTRY_DB") or DEFAULT_DB
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    # Missing settings do not stop the app: the pages report that Grocy failed.
    grocy = Grocy(
        os.environ.get("GROCY_URL", ""), os.environ.get("GROCY_API_KEY", "")
    )
    return create_app(grocy, Store(path))


def create_app(grocy, store) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_BYTES
    # Flask's smaller defaults would refuse long pastes and long review forms.
    app.config["MAX_FORM_MEMORY_SIZE"] = MAX_BYTES
    app.config["MAX_FORM_PARTS"] = 5000

    protect(app)
    cook_web.register(app, grocy, store)

    @app.errorhandler(413)
    def too_large(error):
        message = "That is too large to read. Split the list and paste one part at a time."
        return render_template("paste.html", error=message), 413

    @app.get("/")
    def paste():
        return render_template("paste.html")

    @app.post("/preview")
    def preview():
        text = request.form.get("text", "")

        def again(status, error=None, row_errors=()):
            page = render_template(
                "paste.html", text=text, error=error, row_errors=row_errors
            )
            return page, status

        try:
            parsed, row_errors = parse(text)
        except ParseError as error:
            return again(422, str(error))
        row_errors = [
            {"position": error.index + 1, "reason": error.reason}
            for error in row_errors
        ]
        if not parsed:
            return again(
                422, None if row_errors else "The list is empty.", row_errors
            )
        try:
            catalog = _read_catalog(grocy)
        except GrocyError as error:
            return again(502, f"{error} Your text is kept below.")

        rows = [_clean(asdict(row)) for row in parsed]
        aliases = store.aliases()
        units = _ids_by_name(catalog["units"], "name", "name_plural")
        locations = _ids_by_name(catalog["locations"], "name")
        values = []
        for row in rows:
            product = suggest(row["name"], catalog["products"], aliases)
            values.append(
                {
                    "include": True,
                    "name": row["name"],
                    "product": NEW if product is None else str(product),
                    "quantity": _number(row["quantity"]),
                    "unit": units.get(normalize(row["unit"]), ""),
                    "location": locations.get(normalize(row["location"]), ""),
                    "date": row["expiry_date"] or "",
                }
            )
        batch_id = store.create_batch(rows, row_errors)
        return render_preview(batch_id, rows, values, catalog)

    @app.post("/confirm/<batch_id>")
    def confirm(batch_id):
        rows = store.rows(batch_id)
        if not rows or rows[0].get("kind") == COOK:
            return render_template("result.html", missing=True), 404
        if _started(store.results(batch_id)):
            return already_imported(batch_id)
        # Read now, so that the result page needs no database after the import.
        row_errors = store.row_errors(batch_id)

        values = [_submitted(request.form, index) for index in range(len(rows))]
        decisions = [_decision(index, value) for index, value in enumerate(values)]
        try:
            found = problems(grocy, decisions)
            # Only the "Add to Grocy" button may write or claim the batch.
            if request.form.get("action") != "add":
                return render_preview(
                    batch_id, rows, values, _read_catalog(grocy), found=found,
                    error="Checked. Nothing has been added by this attempt.",
                )
            if not any(decision.include for decision in decisions):
                return render_preview(
                    batch_id, rows, values, _read_catalog(grocy),
                    error="Select at least one row to add.",
                ), 422
            if found:
                return render_preview(
                    batch_id, rows, values, _read_catalog(grocy), found=found,
                    error="Nothing was added by this attempt. Correct the marked "
                    "rows, or untick them.",
                ), 422
            results = run_import(grocy, store, batch_id, decisions)
        except AlreadyImported:
            return already_imported(batch_id)
        except GrocyError as error:
            # Another request may have confirmed this batch in the meantime.
            if _started(store.results(batch_id)):
                return already_imported(batch_id)
            return render_preview(
                batch_id, rows, values, None,
                error=f"{error} Nothing was added by this attempt. Your edits are "
                "kept; try again. If you confirmed this list before, check Grocy.",
            ), 502
        return result_page(rows, row_errors, results)

    def already_imported(batch_id):
        page = result_page(
            store.rows(batch_id), store.row_errors(batch_id),
            store.results(batch_id), repeated=True,
        )
        return page, 409

    def result_page(rows, row_errors, results, repeated=False):
        positions = [_position(index, row) for index, row in enumerate(rows)]
        return render_template(
            "result.html",
            results=[
                {**result, "position": positions[result["index"]]}
                for result in results
            ],
            row_errors=row_errors,
            repeated=repeated,
            labels=STATUS_LABELS,
        )

    def render_preview(batch_id, rows, values, catalog, found=None, error=None):
        """Show the review form. catalog is None when Grocy cannot be read."""
        found = found or {}
        shown = [
            _view(index, row, value, catalog, found.get(index))
            for index, (row, value) in enumerate(zip(rows, values))
        ]
        return render_template(
            "preview.html", batch_id=batch_id, rows=shown, error=error,
            row_errors=store.row_errors(batch_id),
        )

    return app


def _started(results: list[dict]) -> bool:
    return any(result["status"] != "pending" for result in results)


def _read_catalog(grocy) -> dict:
    return {
        "products": [p for p in grocy.products() if is_active(p)],
        "units": grocy.units(),
        "locations": grocy.locations(),
    }


def _clean(row: dict) -> dict:
    """Replace lone surrogates, which JSON allows but a web page cannot hold."""
    return {
        key: value.encode("utf-8", "replace").decode("utf-8")
        if isinstance(value, str) else value
        for key, value in row.items()
    }


def _ids_by_name(items: list[dict], *fields: str) -> dict[str, str]:
    """Map each normalized name to an id, leaving out names that fit several."""
    found = {}
    for item in items:
        for field in fields:
            name = normalize(str(item.get(field) or ""))
            if name:
                found.setdefault(name, set()).add(str(item["id"]))
    return {name: ids.pop() for name, ids in found.items() if len(ids) == 1}


def _position(index: int, row: dict) -> int:
    """The row's one-based position in the pasted list."""
    # Batches saved before positions were stored have none.
    return row.get("position", index + 1)


def _number(value: float) -> str:
    return str(int(value)) if value.is_integer() and value < 1e15 else str(value)


def _submitted(form, index: int) -> dict:
    """One row of the review form, as the text the browser sent."""
    values = {
        field: form.get(f"{field}-{index}", "")
        for field in ("name", "product", "quantity", "unit", "location", "date")
    }
    return {"include": f"include-{index}" in form, **values}


def _decision(index: int, value: dict) -> Decision:
    """Convert form text. Unreadable values become ones that are always rejected."""
    try:
        quantity = float(value["quantity"])
    except ValueError:
        quantity = math.nan
    product_id = None
    if value["product"] != NEW:
        # Only "new" may create a product; a missing choice matches none.
        product_id = _int(value["product"])
        if product_id is None:
            product_id = -1
    return Decision(
        index=index,
        include=value["include"],
        name=value["name"],
        product_id=product_id,
        quantity=quantity,
        unit_id=_int(value["unit"]),
        location_id=_int(value["location"]),
        expiry_date=value["date"].strip() or None,
    )


def _int(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def _view(index, row, value, catalog, problem) -> dict:
    """Add the choices and warnings that the template shows for one row."""
    notes = [problem] if problem else []
    if catalog is None:
        # Offer only what was chosen, so that it is sent again unchanged.
        kept = "Previous choice (Grocy unavailable)"
        products = [(value["product"], "Create new" if value["product"] == NEW else kept)]
        products = [choice for choice in products if choice[0]]
        units = [(value["unit"], kept)] if value["unit"] else []
        locations = [(value["location"], kept)] if value["location"] else []
    else:
        unit_names = {str(u["id"]): str(u.get("name") or u["id"]) for u in catalog["units"]}
        units = list(unit_names.items())
        locations = [
            (str(place["id"]), str(place.get("name") or place["id"]))
            for place in catalog["locations"]
        ]
        products = [(NEW, "Create new")]
        for product in sorted(catalog["products"], key=lambda p: p["name"].casefold()):
            stock = unit_names.get(str(product["qu_id_stock"]), "unknown")
            products.append((str(product["id"]), f"{product['name']} (stock: {stock})"))
            if str(product["id"]) == value["product"] and value["unit"] != str(
                product["qu_id_stock"]
            ):
                notes.append(
                    f"The unit differs from the product's stock unit ({stock}). "
                    "Convert the quantity and select that unit."
                )
        if not value["unit"] and row["unit"]:
            notes.append(f'Pasted unit "{row["unit"]}" is not in Grocy. Choose a unit.')
        if not value["location"] and row["location"]:
            notes.append(
                f'Pasted location "{row["location"]}" is not in Grocy. Choose a location.'
            )
    return {
        **value,
        "index": index,
        "position": _position(index, row),
        "products": products,
        "units": units,
        "locations": locations,
        "notes": notes,
        "estimated": row["expiry_estimated"] and value["date"] == row["expiry_date"],
    }
