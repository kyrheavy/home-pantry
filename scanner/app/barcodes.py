"""UPC and EAN check digits, so a misread digit is rejected."""

import re

_DIGITS = re.compile(r"[0-9]{8}|[0-9]{12}|[0-9]{13}")


def valid(code: str) -> bool:
    if not _DIGITS.fullmatch(code):
        return False
    if _checks_out(code):
        return True
    # Eight digits may also be UPC-E, whose check digit belongs to the long form.
    return len(code) == 8 and code[0] in "01" and _checks_out(_expand_upc_e(code))


def variants(code: str) -> list[str]:
    """The code, and its other spelling if it is a UPC-A (12 or 0 plus 12 digits)."""
    if len(code) == 12:
        return [code, "0" + code]
    if len(code) == 13 and code.startswith("0"):
        return [code, code[1:]]
    return [code]


def _checks_out(code: str) -> bool:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(code[:-1])))
    return (total + int(code[-1])) % 10 == 0


def _expand_upc_e(code: str) -> str:
    system, body, check = code[0], code[1:7], code[7]
    last = body[5]
    if last in "012":
        middle = body[:2] + last + "0000" + body[2:5]
    elif last == "3":
        middle = body[:3] + "00000" + body[3:5]
    elif last == "4":
        middle = body[:4] + "00000" + body[4]
    else:
        middle = body[:5] + "0000" + last
    return system + middle + check
