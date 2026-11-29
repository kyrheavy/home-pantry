"""Suggest a name for a new barcode, from Open Food Facts."""

import requests

BASE = "https://world.openfoodfacts.org"


def lookup(code: str, base_url: str = BASE, timeout: float = 5) -> str:
    """A suggested name, or "" if there is none. Only the code is sent."""
    try:
        reply = requests.get(
            f"{base_url}/api/v2/product/{code}.json?fields=product_name,brands,quantity",
            headers={"User-Agent": "pantry-scanner"},
            timeout=timeout,
        )
        if reply.status_code != 200:
            return ""
        product = reply.json()["product"]
        name = product["product_name"].strip()
        if not name:
            return ""
        brand = str(product.get("brands") or "").split(",")[0].strip()
        # Skip the brand if the name already mentions it.
        if brand and not any(word in name.lower() for word in brand.lower().split()):
            name = f"{brand} {name}"
        size = str(product.get("quantity") or "").strip()
        return (f"{name}, {size}" if size else name)[:150]
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return ""
