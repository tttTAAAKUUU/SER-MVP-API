"""Launch catalogue and the saved pricing configuration.

Prices live here and in platform_settings key `pricing_catalogue`.
The frontend reads them from the API. It does not own the numbers.

shortcut: provider menus are JSON in platform_settings (`provider_menu:{user_id}`).
Move them to a table when menu search needs an index.
"""
from __future__ import annotations

import copy
import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.models.business import Business
from app.models.ops import PlatformSetting

CATALOGUE_KEY = "pricing_catalogue"
MENU_PREFIX = "provider_menu:"
MONEY = Decimal("0.01")

# Client payloads are not allowed to set these. The engine prices the job.
CLIENT_MONEY_KEYS = {
    "price",
    "total",
    "estimated_price",
    "provider_set_price",
    "base_price",
    "customer_total",
    "call_out_fee",
    "travel_fee",
    "booking_fee",
    "price_snapshot",
    "commission_amount",
    "commission_percent",
    "provider_gross",
}


def money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(MONEY, rounding=ROUND_HALF_UP)


def strip_client_prices(details: Optional[dict]) -> dict:
    raw = details or {}
    return {key: value for key, value in raw.items() if key not in CLIENT_MONEY_KEYS}


def _svc(key: str, name: str, price: str, minutes: int, description: str, quote: bool = False) -> dict:
    return {
        "key": key,
        "name": name,
        "description": description,
        "price": price,
        "duration_minutes": minutes,
        "quote": quote,
        "active": True,
    }


LAUNCH_CATALOGUE: dict[str, Any] = {
    "version": 1,
    "currency": "ZAR",
    "commercial": {
        "independent_commission_percent": "15",
        "business_commission_percent": "12",
        "booking_fee": "15.00",
        "referral_discount_percent": "30",
        "referral_discount_cap": "100",
        "influencer_commission_percent": "5",
        # Applied only when the customer supplies a road distance. Not a straight-line fee.
        "travel_bands": [
            {"max_km": "5", "fee": "0"},
            {"max_km": "10", "fee": "30"},
            {"max_km": "15", "fee": "50"},
            {"max_km": "20", "fee": "80"},
        ],
        # Provider menu prices must sit inside this multiple of the SER price.
        "provider_price_ratio": ["0.5", "2"],
    },
    "domestic": {
        "hourly_rate": "100",
        "extra_bathroom_hours": "0.5",
        # Not in the published bedroom table. Configurable launch adjustments.
        "living_area_hours": "0.25",
        "pet_hours": "0.25",
        "provider_materials_fee": "0",
        "five_plus_from": "650",
        "hours": [
            {"bedrooms": 0, "bathrooms": 1, "hours": "2.5", "label": "Studio / bachelor"},
            {"bedrooms": 1, "bathrooms": 1, "hours": "3", "label": "1 bedroom"},
            {"bedrooms": 2, "bathrooms": 1, "hours": "3.5", "label": "2 bedrooms, 1 bathroom"},
            {"bedrooms": 2, "bathrooms": 2, "hours": "4", "label": "2 bedrooms, 2 bathrooms"},
            {"bedrooms": 3, "bathrooms": 1, "hours": "4", "label": "3 bedrooms, 1 bathroom"},
            {"bedrooms": 3, "bathrooms": 2, "hours": "4.5", "label": "3 bedrooms, 2 bathrooms"},
            {"bedrooms": 3, "bathrooms": 3, "hours": "5", "label": "3 bedrooms, 3 bathrooms"},
            {"bedrooms": 4, "bathrooms": 2, "hours": "5.5", "label": "4 bedrooms, 2 bathrooms"},
            {"bedrooms": 4, "bathrooms": 3, "hours": "6", "label": "4 bedrooms, 3 bathrooms"},
        ],
        "multipliers": {
            "standard": "1",
            "deep": "1.5",
            "move_in": "1.6",
            "move_out": "1.6",
            "once_off": "1",
        },
        "quote_types": ["post_construction"],
        "discounts": {
            "once_off": "0",
            "weekly": "0.10",
            "fortnightly": "0.07",
            "monthly": "0.03",
        },
        "services": [
            {"key": "standard", "name": "Standard cleaning", "summary": "Regular clean of the lived-in home.", "from": "250"},
            {"key": "deep", "name": "Deep cleaning", "summary": "A thorough clean. 1.5× the standard estimate.", "from": "375"},
            {"key": "move_in", "name": "Move-in cleaning", "summary": "Empty-home clean before you move in. 1.6× standard.", "from": "400"},
            {"key": "move_out", "name": "Move-out cleaning", "summary": "Empty-home clean when you leave. 1.6× standard.", "from": "400"},
            {"key": "post_construction", "name": "Post-construction cleaning", "summary": "Quoted from the property. The standard price is not applied.", "from": None},
        ],
        "addons": [
            {"key": "cupboards", "name": "Inside kitchen cupboards", "price": "60"},
            {"key": "fridge", "name": "Inside fridge", "price": "50"},
            {"key": "oven", "name": "Oven cleaning", "price": "80"},
            {"key": "windows", "name": "Window cleaning", "price": "80"},
            {"key": "laundry", "name": "Laundry", "price": "60"},
            {"key": "ironing", "name": "Ironing", "price": "50"},
            {"key": "bed_linen", "name": "Changing bed linen", "price": "40"},
            {"key": "carpet", "name": "Carpet cleaning", "price": "200"},
            {"key": "upholstery", "name": "Upholstery cleaning", "price": "150"},
            {"key": "balcony", "name": "Balcony cleaning", "price": "40"},
        ],
    },
    "car_wash": {
        "vehicles": [
            {"key": "hatchback", "name": "Hatchback"},
            {"key": "sedan", "name": "Sedan"},
            {"key": "suv", "name": "SUV"},
            {"key": "bakkie", "name": "Bakkie"},
            {"key": "minibus", "name": "Minibus"},
            {"key": "luxury", "name": "Luxury / oversized"},
        ],
        "quote_vehicles": ["luxury"],
        "packages": [
            {
                "key": "basic",
                "name": "Basic wash",
                "includes": ["Exterior hand wash", "Window cleaning", "Wheel cleaning", "Tyre shine", "Exterior drying"],
                "prices": {"hatchback": "120", "sedan": "120", "suv": "150", "bakkie": "170", "minibus": "200"},
            },
            {
                "key": "full",
                "name": "Full wash",
                "includes": ["Everything in Basic wash", "Interior vacuuming", "Dashboard cleaning", "Interior window cleaning", "Interior surface wipe-down", "Door trims"],
                "prices": {"hatchback": "200", "sedan": "200", "suv": "250", "bakkie": "270", "minibus": "320"},
            },
            {
                "key": "premium",
                "name": "Premium valet",
                "includes": ["Everything in Full wash", "Deeper interior cleaning", "Upholstery cleaning where the provider offers it", "Detailed wheel cleaning", "Interior detailing", "Leather treatment where applicable", "Premium exterior finish"],
                "prices": {"hatchback": "750", "sedan": "750", "suv": "850", "bakkie": "950", "minibus": "1200"},
            },
        ],
        "addons": [
            {"key": "engine_bay", "name": "Engine bay cleaning", "price": "150", "quote": False},
            {"key": "seat_shampoo", "name": "Seat shampoo", "price": "200", "quote": False},
            {"key": "carpet_deep", "name": "Carpet deep cleaning", "price": "150", "quote": False},
            {"key": "leather", "name": "Leather treatment", "price": "150", "quote": False},
            {"key": "pet_hair", "name": "Pet hair removal", "price": "100", "quote": False},
            {"key": "headlights", "name": "Headlight restoration", "price": "250", "quote": False},
            {"key": "machine_polishing", "name": "Machine polishing", "price": "500", "quote": True},
            {"key": "deodorising", "name": "Interior deodorising", "price": "80", "quote": False},
        ],
    },
    "cosmetics": {
        "categories": {
            "hair": [
                _svc("taper_fade", "Taper fade", "200", 45, "Short fade that tapers at the neck."),
                _svc("low_fade", "Low fade", "180", 45, "Fade that sits just above the ear."),
                _svc("mid_fade", "Mid fade", "200", 45, "Fade through the middle of the sides."),
                _svc("high_fade", "High fade", "220", 45, "Fade that starts high on the sides."),
                _svc("skin_fade", "Skin fade", "230", 50, "Fade taken down to the skin."),
                _svc("standard_haircut", "Standard haircut", "150", 30, "Scissor or clipper cut and finish."),
                _svc("haircut_beard", "Haircut and beard trim", "250", 50, "Cut plus a beard shape."),
                _svc("beard_trim", "Beard trim", "100", 20, "Beard shape and lineup."),
                _svc("shape_up", "Hairline / shape-up", "80", 15, "Hairline and edge cleanup."),
                _svc("kids_haircut", "Kids haircut", "120", 30, "Haircut for a child."),
                _svc("wash_blowdry", "Wash and blow-dry", "180", 45, "Wash and blow-dry."),
                _svc("silk_press", "Silk press", "350", 90, "Smooth press. Heat styling."),
                _svc("cornrows", "Cornrows", "150", 120, "Starting price. Length and quantity change the quote.", True),
                _svc("box_braids", "Box braids", "450", 240, "Starting price. Length and size change the quote.", True),
                _svc("knotless_braids", "Knotless braids", "650", 300, "Starting price. Length and size change the quote.", True),
                _svc("stitch_braids", "Stitch braids", "350", 180, "Starting price. Length and size change the quote.", True),
                _svc("wig_install", "Wig installation", "300", 90, "Starting price. The install is quoted.", True),
                _svc("hair_treatment", "Hair treatment", "250", 60, "Starting price. Treatment is quoted.", True),
            ],
            "nails": [
                _svc("basic_manicure", "Basic manicure", "120", 45, "Shape, cuticle care and regular polish."),
                _svc("basic_pedicure", "Basic pedicure", "150", 50, "Shape, cuticle care and regular polish."),
                _svc("gel_manicure", "Gel manicure", "200", 60, "Gel colour on natural nails."),
                _svc("gel_pedicure", "Gel pedicure", "230", 70, "Gel colour pedicure."),
                _svc("gel_overlay", "Gel overlay", "180", 60, "Strengthening gel overlay."),
                _svc("acrylic_full", "Acrylic full set", "350", 90, "Full acrylic set."),
                _svc("acrylic_refill", "Acrylic refill", "250", 75, "Infill on an existing acrylic set."),
                _svc("builder_gel", "Builder gel", "300", 80, "Builder gel overlay or set."),
                _svc("polygel_full", "Polygel full set", "350", 90, "Full polygel set."),
                _svc("luxury_manicure", "Luxury manicure", "300", 75, "Longer manicure with care and finish."),
            ],
            "brows": [
                _svc("brow_shaping", "Brow shaping", "100", 20, "Shape with tweezers."),
                _svc("brow_wax", "Brow waxing", "80", 15, "Wax shape."),
                _svc("brow_threading", "Brow threading", "100", 20, "Thread shape."),
                _svc("brow_tint", "Brow tint", "120", 20, "Tint only."),
                _svc("brow_lamination", "Brow lamination", "350", 45, "Lamination. Lasts several weeks."),
                _svc("brow_shape_tint", "Brow shaping and tint", "180", 30, "Shape plus tint."),
            ],
            "lashes": [
                _svc("classic_lashes", "Classic lash extensions", "450", 90, "One extension per natural lash."),
                _svc("hybrid_lashes", "Hybrid lashes", "550", 105, "Mix of classic and volume."),
                _svc("volume_lashes", "Volume lashes", "650", 120, "Volume fans."),
                _svc("mega_volume", "Mega volume", "800", 150, "Denser volume set."),
                _svc("lash_lift", "Lash lift", "300", 60, "Lift of natural lashes."),
                _svc("lash_tint", "Lash tint", "120", 20, "Tint of natural lashes."),
                _svc("lash_removal", "Lash removal", "100", 30, "Removal of extensions."),
                _svc("lash_refill", "Lash refill", "300", 75, "Starting price for a refill.", True),
            ],
            "makeup": [
                _svc("natural_makeup", "Natural makeup", "350", 60, "Light, everyday makeup."),
                _svc("soft_glam", "Soft glam", "450", 75, "Defined eyes and a softer finish."),
                _svc("full_glam", "Full glam", "600", 90, "Full event makeup."),
                _svc("bridal_makeup", "Bridal makeup", "1000", 120, "Bridal makeup. A trial is booked separately."),
                _svc("occasion_makeup", "Special occasion makeup", "550", 75, "Event makeup that is not bridal."),
                _svc("makeup_trial", "Makeup trial", "500", 75, "Trial before the event."),
            ],
            "massage": [
                _svc("swedish_30", "Swedish massage – 30 min", "350", 30, "Relaxation massage. 30 minutes."),
                _svc("swedish_60", "Swedish massage – 60 min", "550", 60, "Relaxation massage. 60 minutes."),
                _svc("deep_tissue_60", "Deep tissue – 60 min", "650", 60, "Firmer pressure. 60 minutes."),
                _svc("hot_stone_60", "Hot stone – 60 min", "750", 60, "Hot stone massage. 60 minutes."),
                _svc("sports_60", "Sports massage – 60 min", "650", 60, "Sports massage. 60 minutes."),
            ],
        },
        "variation_extras": [
            {"key": "french_tips", "name": "French tips", "price": "50", "groups": ["nails"]},
            {"key": "nail_art", "name": "Nail art", "price": "30", "groups": ["nails"], "quote": True},
            {"key": "soak_off", "name": "Soak-off", "price": "80", "groups": ["nails"]},
        ],
        "mobile_groups": ["makeup"],
    },
    "laundry": {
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
    },
}


def launch_catalogue() -> dict:
    return copy.deepcopy(LAUNCH_CATALOGUE)


async def get_catalogue(db: AsyncSession) -> dict:
    result = await db.execute(select(PlatformSetting).where(PlatformSetting.key == CATALOGUE_KEY))
    row = result.scalar_one_or_none()
    if not row:
        return launch_catalogue()
    data = json.loads(row.value)
    data.setdefault("version", 1)
    data.setdefault("currency", "ZAR")
    if "laundry" not in data:
        data["laundry"] = launch_catalogue()["laundry"]
    return data


async def save_catalogue(db: AsyncSession, incoming: dict) -> dict:
    for section in ("commercial", "domestic", "car_wash", "cosmetics"):
        if section not in incoming:
            raise ValueError(f"Catalogue is missing {section}")
    money(incoming["domestic"]["hourly_rate"])
    money(incoming["commercial"]["booking_fee"])
    money(incoming["commercial"]["independent_commission_percent"])
    money(incoming["commercial"]["business_commission_percent"])
    result = await db.execute(select(PlatformSetting).where(PlatformSetting.key == CATALOGUE_KEY))
    row = result.scalar_one_or_none()
    version = 1
    if row:
        version = int(json.loads(row.value).get("version") or 1) + 1
    saved = copy.deepcopy(incoming)
    if "laundry" not in saved:
        saved["laundry"] = launch_catalogue()["laundry"]
    saved["version"] = version
    saved["currency"] = "ZAR"
    payload = json.dumps(saved)
    if row:
        row.value = payload
    else:
        db.add(PlatformSetting(key=CATALOGUE_KEY, value=payload))
    await db.commit()
    return saved


def find_item(catalogue: dict, key: str) -> Optional[dict]:
    for items in catalogue.get("cosmetics", {}).get("categories", {}).values():
        for item in items:
            if item["key"] == key:
                return item
    if key.startswith("car:"):
        parts = key.split(":")
        if len(parts) != 3:
            return None
        _, package, vehicle = parts
        for pkg in catalogue.get("car_wash", {}).get("packages", []):
            if pkg["key"] == package and vehicle in pkg.get("prices", {}):
                return {"key": key, "name": f"{pkg['name']} · {vehicle}", "price": pkg["prices"][vehicle], "quote": False, "active": True}
    for addon in catalogue.get("car_wash", {}).get("addons", []):
        if key == f"car_addon:{addon['key']}":
            return addon
    for addon in catalogue.get("domestic", {}).get("addons", []):
        if key == f"domestic_addon:{addon['key']}":
            return addon
    return None


def validate_menu_prices(catalogue: dict, prices: dict) -> dict:
    ratio = (catalogue.get("commercial") or {}).get("provider_price_ratio") or ["0.5", "2"]
    clean = {}
    for key, value in (prices or {}).items():
        if str(key).startswith("domestic"):
            raise ValueError("Domestic jobs use the estimate. Bid on the request instead of setting a price.")
        item = find_item(catalogue, str(key))
        if not item or item.get("active") is False:
            raise ValueError(f"Unknown or inactive service: {key}")
        suggested = money(item["price"])
        price = money(value)
        low = money(item["min_price"]) if item.get("min_price") is not None else money(suggested * Decimal(str(ratio[0])))
        high = money(item["max_price"]) if item.get("max_price") is not None else money(suggested * Decimal(str(ratio[1])))
        if price < low or price > high:
            raise ValueError(f"{item.get('name') or key} must be between R{low} and R{high}")
        clean[str(key)] = str(price)
    return clean


def booking_label(catalogue: dict, details: Optional[dict], fallback: Optional[str] = None) -> str:
    payload = details or {}
    key = payload.get("service_key") or payload.get("clean_type") or payload.get("package")
    if key:
        item = find_item(catalogue, str(key))
        if item and item.get("name"):
            return str(item["name"])
        for service in catalogue.get("domestic", {}).get("services", []):
            if service.get("key") == key:
                return str(service.get("name") or key)
        for package in catalogue.get("car_wash", {}).get("packages", []):
            if package.get("key") == key:
                return str(package.get("name") or key)
        return str(key).replace("_", " ")
    return fallback or "Service request"


def group_for(catalogue: dict, service_key: str) -> Optional[str]:
    for group, items in catalogue.get("cosmetics", {}).get("categories", {}).items():
        if any(item["key"] == service_key for item in items):
            return group
    return None


def _menu_prices(raw: Any) -> dict:
    if isinstance(raw, dict):
        prices = raw.get("prices")
        if isinstance(prices, dict):
            return {str(key): str(value) for key, value in prices.items()}
    return {}


async def get_provider_menu(db: AsyncSession, user_id: int) -> dict:
    result = await db.execute(select(PlatformSetting).where(PlatformSetting.key == f"{MENU_PREFIX}{user_id}"))
    row = result.scalar_one_or_none()
    if not row:
        return {"prices": {}}
    data = json.loads(row.value)
    return {"prices": _menu_prices(data)}


async def save_provider_menu(db: AsyncSession, user_id: int, prices: dict) -> dict:
    clean = {str(key): str(money(value)) for key, value in prices.items()}
    payload = json.dumps({"prices": clean})
    key = f"{MENU_PREFIX}{user_id}"
    result = await db.execute(select(PlatformSetting).where(PlatformSetting.key == key))
    row = result.scalar_one_or_none()
    if row:
        row.value = payload
    else:
        db.add(PlatformSetting(key=key, value=payload))
    await db.commit()
    return {"prices": clean}


def business_menu(packages: Any) -> dict:
    stored = None
    if isinstance(packages, dict):
        stored = packages.get("ser_menu") or packages.get("sir_menu")
    if isinstance(stored, dict):
        menu = stored
        return {
            "prices": _menu_prices(menu),
            "assignments": menu.get("assignments") if isinstance(menu.get("assignments"), dict) else {},
        }
    return {"prices": {}, "assignments": {}}


def write_business_menu(packages: Any, prices: dict, assignments: dict) -> dict:
    base = dict(packages) if isinstance(packages, dict) else {"legacy_packages": packages or []}
    menu = {
        "prices": {str(key): str(money(value)) for key, value in prices.items()},
        "assignments": assignments or {},
    }
    base["ser_menu"] = menu
    base["sir_menu"] = menu
    return base


async def price_override(db: AsyncSession, user_id: Optional[int], details: dict, kind: str) -> tuple[Optional[str], str]:
    """Return (provider price or None, independent|business). Ignores anything the client typed as a price."""
    if not user_id or kind == "domestic":
        return None, "independent"
    key = None
    if kind == "cosmetics":
        key = details.get("service_key")
    elif kind == "car_wash":
        package = str(details.get("package") or "")
        vehicle = str(details.get("vehicle_type") or "")
        if package and vehicle:
            key = f"car:{package}:{vehicle}"
    if not key:
        return None, "independent"
    owned = await db.execute(select(Business).where(Business.owner_user_id == user_id))
    business = owned.scalar_one_or_none()
    if business:
        price = business_menu(business.packages)["prices"].get(key)
        return price, "business"
    menu = await get_provider_menu(db, user_id)
    return menu["prices"].get(key), "independent"
