"""Match a receipt name to a Grocy product. No Grocy or web code here."""

from difflib import get_close_matches

CUTOFF = 0.8


def normalize(name: str) -> str:
    return " ".join(name.casefold().split())


def is_active(product: dict) -> bool:
    """False for a product that Grocy marks inactive (active 0, or "0")."""
    return str(product.get("active", 1)) != "0"


def suggest(name: str, products: list[dict], aliases: dict[str, int]) -> int | None:
    """Return the remembered product if it still exists, else a close name match."""
    wanted = normalize(name)
    alias = aliases.get(wanted)
    if any(product["id"] == alias for product in products):
        return alias
    ids = {}
    for product in products:
        ids.setdefault(normalize(product["name"]), product["id"])
    # n must be positive, even with no products.
    close = get_close_matches(wanted, ids, n=len(ids) or 1, cutoff=CUTOFF)
    return next((ids[found] for found in close if _same_words(wanted, found)), None)


def _same_words(first: str, second: str) -> bool:
    """True if the names differ only by plural endings, word for word.

    Similar spelling alone can mean another food: "oat milk" and "goat milk".
    """
    a, b = first.split(), second.split()
    return len(a) == len(b) and all(
        x == y or x in (y + "s", y + "es") or y in (x + "s", x + "es")
        for x, y in zip(a, b)
    )
