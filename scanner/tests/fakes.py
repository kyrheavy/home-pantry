from app.grocy import GrocyError

CODE = "012000171765"
NEW = "036000291452"


class FakeGrocy:
    def __init__(self):
        self.stock, self.default_days = 3.0, 0
        self.barcodes = {CODE: 1}
        self.items = [{"id": 1, "name": "Diet Pepsi", "active": 1}]
        self.created, self.linked, self.added, self.consumed = [], [], [], []
        self.failures = {}
        self.special = None

    def fail_once(self, method, error=GrocyError("boom")):
        self.failures[method] = error

    def _check(self, method):
        if method in self.failures:
            raise self.failures.pop(method)

    def by_barcode(self, code):
        self._check("by_barcode")
        if code not in self.barcodes:
            return None
        number = self.barcodes[code]
        name = next(p["name"] for p in self.items if p["id"] == number)
        return {"id": number, "name": name, "stock": self.stock, "unit": "Can",
                "default_days": self.default_days, "blocked": self.special}

    def products(self):
        return list(self.items)

    def units(self):
        return [{"id": 3, "name": "Can"}]

    def locations(self):
        return [{"id": 2, "name": "Pantry"}]

    def create_product(self, name, location_id, unit_id, default_days):
        self._check("create_product")
        number = len(self.items) + 1
        self.items.append({"id": number, "name": name, "active": 1})
        self.created.append((name, location_id, unit_id, default_days))
        return number

    def link_barcode(self, product_id, code):
        self._check("link_barcode")
        self.barcodes[code] = product_id
        self.linked.append((product_id, code))

    def add(self, product_id, amount, best_before):
        self._check("add")
        self.added.append((product_id, amount, best_before))

    def consume(self, product_id, amount):
        self._check("consume")
        self.consumed.append((product_id, amount))
