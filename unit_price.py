"""
Per-unit price line for deal cards (site + Weekly Snack email).

per_unit = deal price ÷ pack count, shown only for multipacks (pack > 1).

Drinks (Energy Drink / RTD Protein Shake): "$1.42 per can (12 oz)"
Bars / chips / cookies:                    "$1.46/bar"

Hidden when pack count is missing/≤1, price is unknown (incl. price-in-cart),
the item is not a can/bottle (powder sticks), or the per-unit price is outside
a sane band (drinks $0.25–$10, food $0.20–$10).
"""

from __future__ import annotations

import re
from typing import Any

DRINK_CATEGORIES = frozenset({"energy drink", "energy drinks", "rtd protein shake"})
FOOD_UNIT_BY_CATEGORY = {
    "bars": "bar",
    "chips & crunchy": "bag",
    "cookies & sweets": "bag",
}

DRINK_MIN_PER_UNIT = 0.25
DRINK_MAX_PER_UNIT = 10.0
FOOD_MIN_PER_UNIT = 0.20
FOOD_MAX_PER_UNIT = 10.0

# Single can/bottle sizes only; bigger numbers are usually the pack total.
MIN_UNIT_OZ = 4.0
MAX_UNIT_OZ = 24.0

_OZ_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:fl\.?\s*)?oz\b", re.I)
_NOT_A_CAN_RE = re.compile(r"\b(powder|sticks?|packets?|mix)\b", re.I)


def _clean(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "null") else s


def _pack_count(deal: dict) -> int | None:
    try:
        n = int(float(deal.get("pack_count") or deal.get("pack_size") or 0))
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _price(deal: dict) -> float | None:
    if deal.get("price_in_cart"):
        return None
    try:
        p = float(deal.get("new_price"))
    except (TypeError, ValueError):
        return None
    return p if p > 0 else None


def _fmt_oz(val: float) -> str:
    return f"{int(val)} oz" if float(val).is_integer() else f"{val:g} oz"


def drink_unit_size(deal: dict) -> str:
    """Per-can/bottle size like '12 oz' from net_size, else product name."""
    for src in (deal.get("net_size"), deal.get("product_name")):
        text = _clean(src)
        if not text:
            continue
        for m in _OZ_RE.finditer(text):
            try:
                oz = float(m.group(1))
            except ValueError:
                continue
            if MIN_UNIT_OZ <= oz <= MAX_UNIT_OZ:
                return _fmt_oz(oz)
    return ""


def _drink_noun(deal: dict) -> str:
    cat = _clean(deal.get("category")).lower()
    net = _clean(deal.get("net_size")).lower()
    if "can" in net.split() or cat.startswith("energy drink"):
        return "can"
    return "bottle"


def unit_price_info(deal: dict) -> dict | None:
    """
    Return {per_unit, unit, size, kind, text} or None when the line should hide.
    kind is 'drink' or 'food'.
    """
    pack = _pack_count(deal)
    price = _price(deal)
    if not pack or pack <= 1 or price is None:
        return None

    cat = _clean(deal.get("category")).lower()
    per_unit = round(price / pack, 2)

    if cat in DRINK_CATEGORIES:
        name = _clean(deal.get("product_name"))
        if _NOT_A_CAN_RE.search(name):
            return None
        if not (DRINK_MIN_PER_UNIT <= per_unit <= DRINK_MAX_PER_UNIT):
            return None
        noun = _drink_noun(deal)
        size = drink_unit_size(deal)
        text = f"${per_unit:.2f} per {noun}" + (f" ({size})" if size else "")
        return {"per_unit": per_unit, "unit": noun, "size": size, "kind": "drink", "text": text}

    noun = FOOD_UNIT_BY_CATEGORY.get(cat)
    if not noun:
        return None
    unit_raw = _clean(deal.get("pack_unit")).lower()
    if unit_raw in ("bar", "bars"):
        noun = "bar"
    if not (FOOD_MIN_PER_UNIT <= per_unit <= FOOD_MAX_PER_UNIT):
        return None
    text = f"${per_unit:.2f}/{noun}"
    return {"per_unit": per_unit, "unit": noun, "size": "", "kind": "food", "text": text}


def unit_price_text(deal: dict) -> str:
    info = unit_price_info(deal)
    return info["text"] if info else ""


def join_value_line(unit_text: str, protein_text: str) -> str:
    """'$1.46/bar · 14g protein per $1' — either part may be empty."""
    return " · ".join(p for p in (unit_text, protein_text) if p)
