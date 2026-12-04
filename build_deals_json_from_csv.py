import csv
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pandas as pd  # requires: py -m pip install pandas


ROOT = Path(__file__).parent
CSV_PATH = ROOT / "deals_today.csv"
JSON_PATH = ROOT / "deals_today.json"
ITEM_DB_XLSX = ROOT.parent / "snack-buddy" / "Item Database.xlsx"
_SNACK_BUDDY = ROOT.parent / "snack-buddy"
_SNACK_BUDDY_TOOLS = _SNACK_BUDDY / "Tools"
_SNACK_BUDDY_LOGS = _SNACK_BUDDY / "logs"
if _SNACK_BUDDY_TOOLS.is_dir() and str(_SNACK_BUDDY_TOOLS) not in sys.path:
    sys.path.insert(0, str(_SNACK_BUDDY_TOOLS))
from status_taxonomy import is_buyable  # noqa: E402

from protein_metrics import (  # noqa: E402
    apply_category_median_guardrail,
    compute_protein_per_dollar,
)
from product_attr_fill import _sku_key, _url_lookup_keys, _clean  # noqa: E402


def load_item_db_nutrition_confidence(
    db_path: Path | None = None,
) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
    """
    Map Item Database Nutrition_Confidence by (retailer, sku) and URL keys.
    Uses normalized SKUs so Excel floats join to deal string SKUs.
    """
    path = db_path or ITEM_DB_XLSX
    by_sku: dict[tuple[str, str], str] = {}
    by_url: dict[str, str] = {}
    if not path.exists():
        print(f"[Warn] Item Database not found at {path} — confidence gate skipped")
        return by_sku, by_url
    df = pd.read_excel(path)
    for _, row in df.iterrows():
        conf = _clean(row.get("Nutrition_Confidence")).lower()
        if not conf:
            continue
        ret = _clean(row.get("Retailer")).lower()
        sku = _sku_key(row.get("retailer_sku"))
        if ret and sku:
            by_sku[(ret, sku)] = conf
        for uk in _url_lookup_keys(row.get("Canonical_url") or row.get("URL") or ""):
            by_url[uk] = conf
    return by_sku, by_url


def lookup_nutrition_confidence(
    row: pd.Series,
    by_sku: dict[tuple[str, str], str],
    by_url: dict[str, str],
) -> str:
    csv_conf = cell_str(
        row.get("Nutrition_Confidence") or row.get("nutrition_confidence")
    ).lower()
    if csv_conf:
        return csv_conf
    ret = cell_str(row.get("retailer")).lower()
    sku = _sku_key(row.get("retailer_sku"))
    if ret and sku and (ret, sku) in by_sku:
        return by_sku[(ret, sku)]
    for uk in _url_lookup_keys(
        cell_str(row.get("canonical_url") or row.get("retailer_url"))
    ):
        if uk in by_url:
            return by_url[uk]
    return ""


def cell_str(val, default: str = "") -> str:
    """Coerce a CSV cell to str; pandas uses float NaN for blank text fields."""
    if val is None:
        return default
    try:
        if pd.isna(val):
            return default
    except Exception:
        pass
    return str(val).strip()


def cell_bool(val, default: bool = False) -> bool:
    """Coerce a CSV cell to bool; blank/NaN → default."""
    if isinstance(val, bool):
        return val
    s = cell_str(val, "")
    if not s:
        return default
    return s.lower() in ("1", "true", "yes", "y", "t")


def build_product_name(row: pd.Series) -> str:
    """
    Build a readable product name like:
    'Clif Builders Protein Bar Chocolate Mint (1ct)'
    But avoid double brand names like 'Clif Clif Builders ...'
    """
    parts = []

    brand_str = cell_str(row.get("brand"))
    base_str = cell_str(row.get("product_name"))

    if brand_str:
        # Only add brand if base_name doesn't already start with it (case-insensitive)
        if not base_str.lower().startswith(brand_str.lower()):
            parts.append(brand_str)

    if base_str:
        parts.append(base_str)

    flavor_str = cell_str(row.get("flavor"))
    if flavor_str:
        parts.append(flavor_str)

    # Optional pack size in name
    pack_size = row.get("pack_size")
    try:
        if pack_size and not pd.isna(pack_size):
            parts.append(f"({int(pack_size)}ct)")
    except Exception:
        pass

    return " ".join(parts) if parts else "Unknown product"

def get_percent_off(row):
    pct_off_raw = row.get("pct_off")
    price = row.get("price")
    baseline = row.get("baseline")

    try:
        if pct_off_raw is not None and not pd.isna(pct_off_raw):
            return float(pct_off_raw) * 100.0
    except Exception:
        pass

    # Fallback: compute from baseline + price if available
    try:
        if baseline is not None and not pd.isna(baseline):
            baseline = float(baseline)
            price = float(price)
            if baseline > 0 and price <= baseline:
                return max(0.0, (baseline - price) / baseline * 100.0)
    except Exception:
        pass

    return 0.0


def get_streak_days(row):
    """Try a few possible column names for 'days this deal has been active'."""
    streak_cols = [
        "deal_streak_days",
        "streak_days",
        "deal_streak",
        "days_on_deal",
    ]
    for col in streak_cols:
        if col in row and col in row.index:
            val = row.get(col)
            try:
                if val is None or pd.isna(val):
                    return None
                iv = int(val)
                if iv >= 1:
                    return iv
            except Exception:
                return None
    return None


def get_unit_label(row):
    """
    Helper for the black quantity pill on cards, e.g. '1 bar', '5 bars'.
    Falls back to 'ct' if we don't know better.
    """
    pack_size = row.get("pack_size")
    try:
        if pack_size is None or pd.isna(pack_size):
            return None, None
        count = int(pack_size)
    except Exception:
        return None, None

    category = cell_str(row.get("category")).lower()
    section = cell_str(row.get("section")).lower()

    # Treat bar-like things as 'bar(s)'
    if "bar" in category or "bar" in section:
        unit = "bar" if count == 1 else "bars"
    else:
        unit = "ct"

    return count, unit


def main():
    if not CSV_PATH.exists():
        raise SystemExit(f"CSV file not found: {CSV_PATH}")

    df = pd.read_csv(CSV_PATH)
    conf_by_sku, conf_by_url = load_item_db_nutrition_confidence()
    print(
        f"[Confidence] Item DB maps: sku={len(conf_by_sku)} url={len(conf_by_url)}"
    )

    deals = []

    skipped_unbuyable = 0
    for _, row in df.iterrows():
        # Skip items with "unknown" availability - they're likely out of stock or not currently serviced
        availability = row.get("availability_norm", "")
        if isinstance(availability, str) and availability.strip().lower() == "unknown":
            continue

        row_dict = {k: row.get(k) for k in df.columns}
        if not is_buyable(row_dict):
            skipped_unbuyable += 1
            continue

        status = cell_str(row.get("status")).lower()
        price_in_cart = status == "price_in_cart"

        price = row.get("price")
        new_price = None
        try:
            if price is not None and not pd.isna(price) and str(price).strip() != "":
                new_price = float(price)
        except Exception:
            new_price = None
        if new_price is None and not price_in_cart:
            # No usable price, skip (MAP / price-in-cart rows allowed without $)
            continue

        # Original/baseline price (may be missing)
        old_price = None
        baseline = row.get("baseline")
        try:
            if baseline is not None and not pd.isna(baseline):
                old_price = float(baseline)
        except Exception:
            old_price = None

        # MAP / see-price-in-cart: never invent % off or savings
        percent_off = 0.0 if price_in_cart else get_percent_off(row)
        if price_in_cart:
            old_price = None

        # Use original product_name from CSV (not combined with flavor)
        # This allows grouping logic to work properly and display flavors separately
        product_name = cell_str(row.get("product_name"))

        availability = cell_str(row.get("availability_norm"))
        # Let the page generator normalise this; just pass through raw value

        # Deal strength from enrichment (e.g. '🔥 strong', '🟡 mild')
        # Note: We now use percent_off directly for badge determination, but keep this for reference
        deal_strength = cell_str(row.get("deal_strength"))

        # Optional streak days
        streak_days = get_streak_days(row)

        # Optional quantity pill
        pack_count, pack_unit = get_unit_label(row)

        servings_raw = cell_str(row.get("Servings") or row.get("servings"))
        protein_raw = cell_str(
            row.get("Protein_g_per_serving") or row.get("protein_g_per_serving")
        )
        category = cell_str(row.get("category"))
        pack_for_protein = pack_count if pack_count is not None else row.get("pack_size")

        ppd_info = compute_protein_per_dollar(
            protein_g_per_serving=protein_raw,
            servings=servings_raw,
            pack_size=pack_for_protein,
            category=category,
            price=new_price,
            product_name=product_name,
        )
        nut_conf = lookup_nutrition_confidence(row, conf_by_sku, conf_by_url)
        # Site only shows nutrition / protein/$ for gold, verified, or single.
        site_nutrition_ok = nut_conf in ("gold", "verified", "single")
        show_protein = protein_raw if site_nutrition_ok else ""
        # Prefer effective servings used for protein/$ (after pack clamps).
        if site_nutrition_ok and ppd_info.get("servings_used") is not None:
            su = ppd_info["servings_used"]
            show_servings = (
                str(int(su)) if float(su).is_integer() else str(su)
            )
        else:
            show_servings = servings_raw if site_nutrition_ok else ""

        deal = {
            "product_name": product_name,
            # Also include brand and flavor separately for grouping logic
            "brand": cell_str(row.get("brand")),
            "flavor": cell_str(row.get("flavor")),
            "retailer": cell_str(row.get("retailer")),
            # Top-level grouping: Food / Drinks
            "section": cell_str(row.get("section")),
            # Sub-category within that section: bars, chips, energy drinks, etc.
            "category": category,
            "old_price": old_price,
            "new_price": new_price,
            "percent_off": round(float(percent_off), 1),
            "image_url": cell_str(row.get("image_url")),
            "servings": show_servings,
            "protein_g_per_serving": show_protein,
            "net_size": cell_str(row.get("Net_size") or row.get("net_size")),
            "nutrition_confidence": nut_conf,
            "retailer_url": cell_str(row.get("canonical_url")),
            "retailer_sku": cell_str(row.get("retailer_sku")),
            "availability": availability,
            "pickup_available": cell_str(row.get("pickup_available")),
            "shipping_available": cell_str(row.get("shipping_available")),
            "verified_at": cell_str(row.get("timestamp")),
            "deal_strength": deal_strength,
            "pack_count": pack_count,
            "pack_unit": pack_unit,
            "streak_days": streak_days,
            "page_title": cell_str(row.get("page_title")),
            "seller": cell_str(row.get("seller")),
            "requires_card": cell_bool(row.get("requires_card"), False),
            "requires_clip": cell_bool(row.get("requires_clip"), False),
            "promo_start": cell_str(row.get("promo_start")),
            "promo_end": cell_str(row.get("promo_end")),
            "status": status,
            "price_in_cart": price_in_cart,
            "protein_per_dollar": None,  # filled after median guardrail
            "servings_used": ppd_info.get("servings_used") if site_nutrition_ok else None,
            "total_protein_g": ppd_info.get("total_protein_g") if site_nutrition_ok else None,
            "_site_nutrition_ok": site_nutrition_ok,
            "_ppd_meta": ppd_info,  # stripped before write
        }

        deals.append(deal)

    # Soft median guardrail (3x + untrusted confidence), then hide outliers.
    meta_rows = []
    for d in deals:
        meta = d.get("_ppd_meta") or {}
        meta_rows.append(
            {
                "category": d.get("category"),
                "protein_per_dollar": meta.get("protein_per_dollar"),
                "outlier": bool(meta.get("outlier")),
                "skip_reason": meta.get("skip_reason") or "",
                "nutrition_confidence": d.get("nutrition_confidence") or "",
                "_deal": d,
            }
        )
    apply_category_median_guardrail(meta_rows)
    for row in meta_rows:
        d = row["_deal"]
        meta = d.get("_ppd_meta") or {}
        meta["outlier"] = bool(row.get("outlier"))
        if row.get("skip_reason"):
            meta["skip_reason"] = row["skip_reason"]
        if row.get("category_median_ppd") is not None:
            meta["category_median_ppd"] = row["category_median_ppd"]
        d["_ppd_meta"] = meta
        site_ok = bool(d.pop("_site_nutrition_ok", False))
        if (
            site_ok
            and not meta.get("outlier")
            and meta.get("protein_per_dollar") is not None
        ):
            d["protein_per_dollar"] = int(meta["protein_per_dollar"])
        else:
            d["protein_per_dollar"] = None

    # Outlier log + coverage report
    outliers = []
    by_cat = Counter()
    by_ret = Counter()
    have_ppd = 0
    for d in deals:
        meta = d.pop("_ppd_meta", {}) or {}
        if meta.get("outlier"):
            outliers.append(
                {
                    "retailer": d.get("retailer") or "",
                    "brand": d.get("brand") or "",
                    "product_name": d.get("product_name") or "",
                    "flavor": d.get("flavor") or "",
                    "category": d.get("category") or "",
                    "pack_count": d.get("pack_count") if d.get("pack_count") is not None else "",
                    "protein_g_per_serving": meta.get("protein_g_per_serving") or "",
                    "servings_used": meta.get("servings_used") or "",
                    "total_protein_g": meta.get("total_protein_g") or "",
                    "price": d.get("new_price") if d.get("new_price") is not None else "",
                    "protein_per_dollar": meta.get("protein_per_dollar") or "",
                    "skip_reason": meta.get("skip_reason") or "",
                    "category_median_ppd": meta.get("category_median_ppd") or "",
                    "canonical_url": d.get("retailer_url") or "",
                }
            )
        if d.get("protein_per_dollar") is not None:
            have_ppd += 1
            by_cat[(d.get("category") or "unknown").strip() or "unknown"] += 1
            by_ret[(d.get("retailer") or "unknown").strip() or "unknown"] += 1

    day = date.today().isoformat()
    outlier_path = _SNACK_BUDDY_LOGS / f"protein_per_dollar_outliers_{day}.csv"
    _SNACK_BUDDY_LOGS.mkdir(parents=True, exist_ok=True)
    out_headers = [
        "retailer",
        "brand",
        "product_name",
        "flavor",
        "category",
        "pack_count",
        "protein_g_per_serving",
        "servings_used",
        "total_protein_g",
        "price",
        "protein_per_dollar",
        "skip_reason",
        "category_median_ppd",
        "canonical_url",
    ]
    with outlier_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=out_headers)
        w.writeheader()
        w.writerows(outliers)

    JSON_PATH.write_text(json.dumps(deals, indent=2), encoding="utf-8")
    msg = f"Wrote {JSON_PATH} with {len(deals)} deals."
    if skipped_unbuyable:
        msg += f" (skipped {skipped_unbuyable} unbuyable)"
    print(msg)
    print(f"[Protein/$] With value: {have_ppd}/{len(deals)}")
    print(f"[Protein/$] Outliers hidden: {len(outliers)} → {outlier_path}")
    print("[Protein/$] By category:")
    for k, v in sorted(by_cat.items(), key=lambda kv: (-kv[1], kv[0].lower())):
        print(f"  {k}: {v}")
    print("[Protein/$] By retailer:")
    for k, v in sorted(by_ret.items(), key=lambda kv: (-kv[1], kv[0].lower())):
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()

