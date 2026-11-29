"""Read a pasted ChatGPT reply into rows. No Grocy or web code here."""

import json
import math
import re
from dataclasses import dataclass
from datetime import date

FIELDS = ("name", "quantity", "unit", "location", "expiry_date", "expiry_estimated")
ITEM_LIST_START = re.compile(r"\[\s*\{")


class ParseError(Exception):
    """No item list could be read from the text."""


@dataclass
class Row:
    name: str
    quantity: float
    unit: str
    location: str
    expiry_date: str | None
    expiry_estimated: bool
    position: int  # one-based position in the pasted list


@dataclass
class RowError:
    index: int  # zero-based position in the pasted list
    reason: str


def parse(text: str) -> tuple[list[Row], list[RowError]]:
    rows, errors = [], []
    for index, item in enumerate(_find_list(text)):
        try:
            rows.append(_to_row(item, index + 1))
        except ValueError as error:
            errors.append(RowError(index, str(error)))
    return rows, errors


def _find_list(text: str) -> list:
    """Return the only JSON list holding an object, else an empty list if one is present.

    Raise rather than guess when items could be lost: several such lists, or a broken one.
    """
    decoder = json.JSONDecoder()
    found = []
    empty = None
    start = text.find("[")
    while start != -1:
        resume = start + 1
        try:
            value, end = decoder.raw_decode(text, start)
        except (ValueError, RecursionError) as error:
            # "[{" opens an item list; other brackets, such as "[note]", are prose.
            if ITEM_LIST_START.match(text, start):
                raise ParseError(
                    "The list is incomplete or malformed. Paste the whole reply again."
                ) from error
            if isinstance(error, RecursionError):
                raise ParseError("The list is nested too deeply to read.") from error
        else:
            # Skip past the whole list, so lists nested in it are not read again.
            resume = end
            if any(isinstance(item, dict) for item in value):
                found.append(value)
            elif not value:
                empty = value
        start = text.find("[", resume)
    if len(found) > 1:
        raise ParseError("Found several lists; paste only one, or combine them")
    if found:
        return found[0]
    if empty is not None:
        return empty
    raise ParseError("No item list found. Paste the whole reply, including the [ ] list.")


def _to_row(item, position: int) -> Row:
    if not isinstance(item, dict):
        raise ValueError("entry is not an object")
    missing = [field for field in FIELDS if field not in item]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")

    name = item["name"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be non-empty text")

    estimated = item["expiry_estimated"]
    if not isinstance(estimated, bool):
        raise ValueError("expiry_estimated must be true or false")

    return Row(
        name=name.strip(),
        quantity=_quantity(item["quantity"]),
        unit=_optional_text(item, "unit"),
        location=_optional_text(item, "location"),
        expiry_date=_expiry_date(item["expiry_date"]),
        expiry_estimated=estimated,
        position=position,
    )


def _quantity(value) -> float:
    # bool is a subclass of int, so exclude it explicitly.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except OverflowError:
            number = math.inf
        if math.isfinite(number) and number > 0:
            return number
    raise ValueError("quantity must be a number greater than zero")


def _optional_text(item: dict, field: str) -> str:
    """Null or blank becomes "", for the user to choose during review."""
    value = item[field]
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    return value.strip()


def _expiry_date(value) -> str | None:
    if value is None or value == "":
        return None
    # fromisoformat also accepts forms such as 20261205, so check the shape first.
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise ValueError("expiry_date must be a real date as YYYY-MM-DD, or null")
