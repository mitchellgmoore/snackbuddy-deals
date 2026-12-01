"""
Protein-per-dollar helpers for deals + catalog.

total_protein_g = protein_g_per_serving × servings
protein_per_dollar = round(total_protein_g / price)  # whole grams

Servings: use Item DB Servings when present; if blank, pack count only for
bars and single-serve / RTD drinks. Never invent protein grams.
"""

from __future__ import annotations

from typing import Any

# Category-normalized keys → max g protein per $1 before flagging as outlier
OUTLIER_MAX_G_PER_DOLLAR: dict[str, float] = {
    "bars": 25.0,
    "bar": 25.0,
    "rtd protein shake": 30.0,
    "protein shake": 30.0,
    "shake": 30.0,
}

# Categories that may fall back to pack_size when Servings is blank
_PACK_FALLBACK_CATEGORIES = frozenset(
    {
        "bars",
        "bar",
        "rtd protein shake",
        "protein shake",
        "shake",
        "energy drink",
        "drinks",
        "meat snack",
        "cookies & sweets",
    }
)


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if isinstance(val, float) and val != val:  # NaN
            return None
        return float(val)
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "null"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def normalize_category(category: str | None) -> str:
    return " ".join(str(category or "").strip().lower().split())


def effective_servings(
    servings: Any,
    pack_size: Any,
    category: str | None,
) -> float | None:
    """
    Servings from DB if present and > 0.
    Else pack count for bars / single-serve drinks only.
    """
    s = _to_float(servings)
    if s is not None and s > 0:
        return s

    cat = normalize_category(category)
    pack = _to_float(pack_size)
    if pack is None or pack <= 0:
        return None
    if cat in _PACK_FALLBACK_CATEGORIES or cat.startswith("bar"):
        return pack
    # Single-serve RTD-like names without exact category match
    if "shake" in cat or "drink" in cat:
        return pack
    return None


def is_outlier(category: str | None, protein_per_dollar: float) -> bool:
    cat = normalize_category(category)
    limit = OUTLIER_MAX_G_PER_DOLLAR.get(cat)
    if limit is None:
        # Soft catch-all: absurd values almost always mean bad servings
        return protein_per_dollar > 80.0
    return protein_per_dollar > limit


def compute_protein_per_dollar(
    *,
    protein_g_per_serving: Any,
    servings: Any,
    pack_size: Any,
    category: str | None,
    price: Any,
) -> dict[str, Any]:
    """
    Returns dict with:
      protein_g_per_serving, servings_used, total_protein_g,
      protein_per_dollar (int | None), outlier (bool), skip_reason (str)
    """
    out: dict[str, Any] = {
        "protein_g_per_serving": None,
        "servings_used": None,
        "total_protein_g": None,
        "protein_per_dollar": None,
        "outlier": False,
        "skip_reason": "",
    }
    protein = _to_float(protein_g_per_serving)
    if protein is None or protein <= 0:
        out["skip_reason"] = "missing_protein"
        return out
    out["protein_g_per_serving"] = protein

    price_f = _to_float(price)
    if price_f is None or price_f <= 0:
        out["skip_reason"] = "missing_price"
        return out

    servings_eff = effective_servings(servings, pack_size, category)
    if servings_eff is None:
        out["skip_reason"] = "missing_servings"
        return out
    out["servings_used"] = servings_eff

    total = protein * servings_eff
    out["total_protein_g"] = total
    ppd = int(round(total / price_f))
    if ppd <= 0:
        out["skip_reason"] = "zero_result"
        return out

    if is_outlier(category, float(ppd)):
        out["outlier"] = True
        out["protein_per_dollar"] = ppd  # kept for logging; UI should hide
        out["skip_reason"] = "outlier"
        return out

    out["protein_per_dollar"] = ppd
    return out
