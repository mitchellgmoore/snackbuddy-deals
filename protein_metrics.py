"""
Protein-per-dollar helpers for deals + catalog.

total_protein_g = protein_g_per_serving × servings
protein_per_dollar = round(total_protein_g / price)  # whole grams

Servings: use Item DB Servings when present; if blank, pack count only for
bars and single-serve / RTD drinks. Never invent protein grams.
"""

from __future__ import annotations

from typing import Any

# Hard ceiling: nothing realistic is cheaper than this many g protein per $1
OUTLIER_MAX_G_PER_DOLLAR = 30.0

# Categories excluded from protein/$ entirely (not protein products)
PROTEIN_PER_DOLLAR_EXCLUDED_CATEGORIES = frozenset(
    {
        "pre-workout",
        "pre workout",
        "preworkout",
        "energy drink",
        "energy drinks",
    }
)

# Protein g per serving caps by category (hold when above)
PROTEIN_G_PER_SERVING_CAPS: dict[str, float] = {
    "bars": 35.0,
    "bar": 35.0,
    "rtd protein shake": 50.0,
    "protein shake": 50.0,
    "shake": 50.0,
    "protein powder": 60.0,
    "powder": 60.0,
    "meat snack": 30.0,
    "chips": 30.0,
    "chip": 30.0,
    "cookies & sweets": 30.0,
    "snacks": 30.0,
    "snack": 30.0,
}

# Soft median rule: hold when g/$ > 3x category median AND confidence is weak
CATEGORY_MEDIAN_MULTIPLIER = 3.0
TRUSTED_NUTRITION_CONFIDENCE = frozenset({"gold", "verified"})

# Categories that may fall back to pack_size when Servings is blank
# (pack is a count of single-serve units: bars, bags, sticks, bottles, etc.)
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
        "chips & crunchy",
        "chips",
        "chip",
        # Protein powder tubs/canisters: pack_size is NOT servings-per-container.
        # Stick-pack multipacks should carry an explicit Servings value.
        "wraps",
        "wrap",
    }
)

# Pack=1 multi-serve bags/boxes — do not clamp servings down to pack
_MULTI_SERVE_NAME_HINTS = (
    "bite",
    "bites",
    "ball",
    "balls",
    "mini",
    "minis",
    "cluster",
    "clusters",
    "puck",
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


def category_excluded_from_protein_per_dollar(category: str | None) -> bool:
    return normalize_category(category) in PROTEIN_PER_DOLLAR_EXCLUDED_CATEGORIES


def _is_bars_category(cat: str) -> bool:
    return cat in ("bars", "bar") or cat.startswith("bar")


def _multi_serve_product(product_name: str | None) -> bool:
    tokens = " ".join(str(product_name or "").lower().split()).replace("-", " ").split()
    token_set = set(tokens)
    return any(h in token_set for h in _MULTI_SERVE_NAME_HINTS)


def protein_g_per_serving_cap(category: str | None) -> float | None:
    cat = normalize_category(category)
    if cat in PROTEIN_G_PER_SERVING_CAPS:
        return PROTEIN_G_PER_SERVING_CAPS[cat]
    if _is_bars_category(cat):
        return PROTEIN_G_PER_SERVING_CAPS["bars"]
    if "shake" in cat:
        return PROTEIN_G_PER_SERVING_CAPS["rtd protein shake"]
    if "powder" in cat:
        return PROTEIN_G_PER_SERVING_CAPS["protein powder"]
    if "chip" in cat or "snack" in cat:
        return 30.0
    return None


def effective_servings(
    servings: Any,
    pack_size: Any,
    category: str | None,
    *,
    product_name: str | None = None,
) -> float | None:
    """
    Servings from DB if present and > 0.
    Else pack count for bars / single-serve drinks only.

    Defensive clamps:
      - bars: servings > pack → pack (multipack panel on a smaller pack),
        except multi-serve bag products (bites/balls/minis/…)
      - meat snack: servings == 1 and pack > 1 → pack (per-stick panel)
    """
    cat = normalize_category(category)
    pack = _to_float(pack_size)
    s = _to_float(servings)

    if s is not None and s > 0:
        if (
            _is_bars_category(cat)
            and pack is not None
            and pack > 0
            and s > pack
            and not _multi_serve_product(product_name)
        ):
            return pack
        if cat == "meat snack" and pack is not None and pack > 1 and s == 1:
            return pack
        return s

    if pack is None or pack <= 0:
        return None
    # Never treat tub/canister pack count as servings-per-container
    if "powder" in cat:
        return None
    if cat in _PACK_FALLBACK_CATEGORIES or cat.startswith("bar"):
        return pack
    # Single-serve RTD-like / crunchy bag multipacks without exact category match
    if "shake" in cat or "drink" in cat or "chip" in cat or "snack" in cat:
        return pack
    return None


def is_ppd_hard_outlier(protein_per_dollar: float) -> bool:
    """Hold when g/$ exceeds the universal ceiling (nothing realistic is that cheap)."""
    return protein_per_dollar > OUTLIER_MAX_G_PER_DOLLAR


def is_protein_per_serving_outlier(
    category: str | None, protein_g_per_serving: float
) -> bool:
    cap = protein_g_per_serving_cap(category)
    if cap is None:
        return False
    return protein_g_per_serving > cap


def compute_protein_per_dollar(
    *,
    protein_g_per_serving: Any,
    servings: Any,
    pack_size: Any,
    category: str | None,
    price: Any,
    product_name: str | None = None,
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
    if category_excluded_from_protein_per_dollar(category):
        out["skip_reason"] = "excluded_category"
        return out

    protein = _to_float(protein_g_per_serving)
    if protein is None or protein <= 0:
        out["skip_reason"] = "missing_protein"
        return out
    out["protein_g_per_serving"] = protein

    if is_protein_per_serving_outlier(category, protein):
        out["outlier"] = True
        cap = protein_g_per_serving_cap(category)
        out["skip_reason"] = f"protein_per_serving_gt_{int(cap) if cap else '?'}"

    price_f = _to_float(price)
    if price_f is None or price_f <= 0:
        if not out["skip_reason"]:
            out["skip_reason"] = "missing_price"
        return out

    servings_eff = effective_servings(
        servings, pack_size, category, product_name=product_name
    )
    if servings_eff is None:
        if not out["skip_reason"]:
            out["skip_reason"] = "missing_servings"
        return out
    out["servings_used"] = servings_eff

    total = protein * servings_eff
    out["total_protein_g"] = total
    ppd = int(round(total / price_f))
    if ppd <= 0:
        if not out["skip_reason"]:
            out["skip_reason"] = "zero_result"
        return out

    out["protein_per_dollar"] = ppd  # kept for logging even when outlier

    if out["outlier"]:
        return out

    if is_ppd_hard_outlier(float(ppd)):
        out["outlier"] = True
        out["skip_reason"] = "ppd_gt_30"
        return out

    return out


def apply_category_median_guardrail(
    rows: list[dict[str, Any]],
    *,
    multiplier: float = CATEGORY_MEDIAN_MULTIPLIER,
) -> list[dict[str, Any]]:
    """
    Mark protein/$ outliers when g/$ > multiplier × category median AND
    Nutrition_Confidence is not gold/verified.

    Each row needs: category, protein_per_dollar, outlier, nutrition_confidence.
    Mutates and returns the same list.
    """
    from statistics import median

    by_cat: dict[str, list[float]] = {}
    for row in rows:
        if row.get("outlier"):
            continue
        ppd = row.get("protein_per_dollar")
        if ppd is None:
            continue
        try:
            ppd_f = float(ppd)
        except (TypeError, ValueError):
            continue
        if ppd_f <= 0:
            continue
        cat = normalize_category(row.get("category"))
        by_cat.setdefault(cat, []).append(ppd_f)

    medians = {cat: median(vals) for cat, vals in by_cat.items() if vals}

    for row in rows:
        if row.get("outlier"):
            continue
        ppd = row.get("protein_per_dollar")
        if ppd is None:
            continue
        try:
            ppd_f = float(ppd)
        except (TypeError, ValueError):
            continue
        conf = str(row.get("nutrition_confidence") or "").strip().lower()
        if conf in TRUSTED_NUTRITION_CONFIDENCE:
            continue
        cat = normalize_category(row.get("category"))
        med = medians.get(cat)
        if med is None or med <= 0:
            continue
        if ppd_f > multiplier * med:
            row["outlier"] = True
            row["skip_reason"] = "above_3x_category_median_untrusted"
            row["category_median_ppd"] = med
    return rows
