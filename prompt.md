# Pantry prompt

Copy everything in the box below into ChatGPT, together with your receipt photo or your description of the food. Paste the reply into the import page.

```text
List the food in the attached receipt photo or in my description.

Reply with only a JSON array. No other text.

Each entry is an object with exactly these six fields:
- "name": the food's name as text. If it comes from a receipt, keep the receipt's wording.
- "quantity": a number greater than zero, counted in "unit". For example, two 1-litre cartons are quantity 2 with unit "carton".
- "unit": exactly one of "piece", "pack", "carton", "can", "bag", "g" or "ml". Use no other unit. If none fits, use "piece" and count "quantity" in pieces.
- "location": where it is normally stored: exactly one of "Fridge", "Freezer" or "Pantry". Use no other location.
- "expiry_date": the date as "YYYY-MM-DD", or null for food that does not perish.
- "expiry_estimated": true or false.

Rules:
- One entry per food item.
- Skip lines that are not food, such as cleaning products, bags, discounts, taxes and totals.
- If an expiry date is shown or I state it, use it and set "expiry_estimated" to false.
- If a perishable food has no expiry date, estimate one from the purchase date (or today if unknown) and set "expiry_estimated" to true.
- For non-perishable food with no stated date, set "expiry_date" to null and "expiry_estimated" to false.

Example:
[
  {"name": "Milk", "quantity": 2, "unit": "carton", "location": "Fridge", "expiry_date": "2026-12-05", "expiry_estimated": true},
  {"name": "Salt", "quantity": 1, "unit": "bag", "location": "Pantry", "expiry_date": null, "expiry_estimated": false}
]
```
