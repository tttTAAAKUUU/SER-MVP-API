"""Laundry and shoe pricing. Catalogue numbers win; the browser cannot set the total."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from app.services.catalogue import money

# Straight-line km is multiplied by this when no routing API is configured.
ROAD_FACTOR = Decimal("1.3")

DEFAULT_LAUNDRY = {
    "bags": [
        {"key": "small", "name": "Small bag up to 5kg", "price": "120", "max_kg": "5"},
        {"key": "standard", "name": "Standard bag up to 8kg", "price": "180", "max_kg": "8"},
        {"key": "large", "name": "Large bag up to 12kg", "price": "250", "max_kg": "12"},
    ],
    "extra_kg": "25",
    "includes": "Wash, dry, fold and basic sorting.",
    "addons": [
        {"key": "ironing", "name": "Ironing", "price": "60", "per": "bag"},
        {"key": "express", "name": "Express", "price": "80", "per": "order"},
        {"key": "delicate", "name": "Delicate", "price": "40", "per": "from"},
        {"key": "bedding", "name": "Bedding", "price": None, "per": "quote"},
        {"key": "stain", "name": "Stain treatment", "price": "40", "per": "from"},
    ],
    "shoes": [
        {"key": "light", "name": "Light clean", "price": "100"},
        {"key": "moderate", "name": "Moderate clean", "price": "150"},
        {"key": "heavy", "name": "Heavy clean", "price": "220"},
        {"key": "premium", "name": "Premium / specialist", "price": "250", "quote": True},
    ],
    "collection_delivery_included_km": "5",
}


def laundry_catalogue(catalogue: dict) -> dict:
    data = dict(DEFAULT_LAUNDRY)
    data.update(catalogue.get("laundry") or {})
    return data


def _bag_price(cfg: dict, size: str) -> Decimal:
    for bag in cfg["bags"]:
        if bag["key"] == size:
            return money(bag["price"])
    raise ValueError(f"Unknown bag size: {size}")


def _shoe_row(cfg: dict, condition: str) -> dict:
    for row in cfg["shoes"]:
        if row["key"] == condition:
            return row
    raise ValueError(f"Unknown shoe condition: {condition}")


def road_km(straight_km: Optional[float]) -> Optional[Decimal]:
    if straight_km is None:
        return None
    return money(Decimal(str(straight_km)) * ROAD_FACTOR)


def travel_fee(catalogue: dict, km: Optional[Decimal]) -> Decimal:
    if km is None:
        return money(0)
    bands = (catalogue.get("commercial") or {}).get("travel_bands") or []
    fee = money(0)
    for band in bands:
        fee = money(band["fee"])
        if km <= money(band["max_km"]):
            return fee
    return fee


def price_laundry(catalogue: dict, details: dict, distance_km: Optional[float] = None, partner_prices: Optional[dict] = None, road: bool = False, distance_source: Optional[str] = None) -> dict:
    cfg = laundry_catalogue(catalogue)
    if partner_prices:
        cfg.update({key: value for key, value in partner_prices.items() if value not in (None, "", [])})
    bags = details.get("bags") or []
    if not bags and int(details.get("bag_count") or 0) > 0:
        bags = [{"size": "standard", "extra_kg": 0} for _ in range(int(details["bag_count"]))]
    shoes = details.get("shoes") or []
    if not shoes and int(details.get("shoe_pair_count") or 0) > 0:
        shoes = [{"shoe_type": "trainers", "pairs": int(details["shoe_pair_count"]), "condition": "moderate", "specialist": False}]
    if not bags and not shoes:
        raise ValueError("Add at least one bag or shoe pair")

    laundry_total = Decimal("0")
    bag_count = 0
    for bag in bags:
        size = bag.get("size") or "standard"
        extra = money(bag.get("extra_kg") or 0)
        if extra < 0:
            raise ValueError("Extra weight cannot be negative")
        laundry_total += _bag_price(cfg, size) + extra * money(cfg["extra_kg"])
        bag_count += 1

    addons = details.get("addons") or {}
    addon_total = Decimal("0")
    requires_quote = False
    if addons.get("ironing"):
        addon_total += money(next(a["price"] for a in cfg["addons"] if a["key"] == "ironing")) * bag_count
    if addons.get("express"):
        addon_total += money(next(a["price"] for a in cfg["addons"] if a["key"] == "express"))
    if addons.get("delicate"):
        addon_total += money(next(a["price"] for a in cfg["addons"] if a["key"] == "delicate"))
    if addons.get("stain"):
        addon_total += money(next(a["price"] for a in cfg["addons"] if a["key"] == "stain"))
    if addons.get("bedding"):
        requires_quote = True

    shoe_total = Decimal("0")
    pair_count = 0
    for item in shoes:
        pairs = int(item.get("pairs") or 0)
        if pairs < 1:
            raise ValueError("Each shoe line needs at least one pair")
        condition = "premium" if item.get("specialist") else (item.get("condition") or "moderate")
        row = _shoe_row(cfg, condition)
        shoe_total += money(row["price"]) * pairs
        pair_count += pairs
        if row.get("quote") or item.get("specialist"):
            requires_quote = True

    km = money(distance_km) if road and distance_km is not None else road_km(distance_km)
    delivery = travel_fee(catalogue, km)
    discount = money(details.get("discount_amount") or 0)
    extra = money(details.get("approved_extra") or 0)
    subtotal = laundry_total + shoe_total + addon_total + delivery + extra - discount
    if subtotal < 0:
        subtotal = Decimal("0")
    commission_percent = money((catalogue.get("commercial") or {}).get("business_commission_percent") or "12")
    commission = money(subtotal * commission_percent / Decimal("100"))
    return {
        "laundry": str(money(laundry_total)),
        "shoes": str(money(shoe_total)),
        "addons": str(money(addon_total)),
        "collection_delivery": str(delivery),
        "collection_delivery_note": "Charged once for collection and return.",
        "distance_km": str(km) if km is not None else None,
        "distance_source": distance_source or (("routing_api" if road else "straight_line_x_1.3") if km is not None else "unavailable"),
        "discounts": str(discount),
        "approved_extra": str(extra),
        "total": str(money(subtotal)),
        "commission_percent": str(commission_percent),
        "commission_amount": str(commission),
        "partner_gross": str(money(subtotal - commission)),
        "bag_count": bag_count,
        "shoe_pair_count": pair_count,
        "requires_quote": requires_quote,
        "bag_lines": bags,
        "shoe_lines": shoes,
        "addons_selected": addons,
    }
