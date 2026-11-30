import json
import sys
from pathlib import Path

import pandas as pd  # requires: py -m pip install pandas


ROOT = Path(__file__).parent
CSV_PATH = ROOT / "deals_today.csv"
JSON_PATH = ROOT / "deals_today.json"
_SNACK_BUDDY_TOOLS = ROOT.parent / "snack-buddy" / "Tools"
if _SNACK_BUDDY_TOOLS.is_dir() and str(_SNACK_BUDDY_TOOLS) not in sys.path:
    sys.path.insert(0, str(_SNACK_BUDDY_TOOLS))
from status_taxonomy import is_buyable  # noqa: E402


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

        deal = {
            "product_name": product_name,
            # Also include brand and flavor separately for grouping logic
            "brand": cell_str(row.get("brand")),
            "flavor": cell_str(row.get("flavor")),
            "retailer": cell_str(row.get("retailer")),
            # Top-level grouping: Food / Drinks
            "section": cell_str(row.get("section")),
            # Sub-category within that section: bars, chips, energy drinks, etc.
            "category": cell_str(row.get("category")),
            "old_price": old_price,
            "new_price": new_price,
            "percent_off": round(float(percent_off), 1),
            "image_url": cell_str(row.get("image_url")),
            "servings": cell_str(row.get("Servings") or row.get("servings")),
            "protein_g_per_serving": cell_str(
                row.get("Protein_g_per_serving") or row.get("protein_g_per_serving")
            ),
            "net_size": cell_str(row.get("Net_size") or row.get("net_size")),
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
        }

        deals.append(deal)

    JSON_PATH.write_text(json.dumps(deals, indent=2), encoding="utf-8")
    msg = f"Wrote {JSON_PATH} with {len(deals)} deals."
    if skipped_unbuyable:
        msg += f" (skipped {skipped_unbuyable} unbuyable)"
    print(msg)


if __name__ == "__main__":
    main()

