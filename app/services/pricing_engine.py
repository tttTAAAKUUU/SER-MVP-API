"""Dynamic pricing engine for SER marketplace.

Commercial amounts come from the catalogue (database when an admin has saved one,
otherwise the launch catalogue). Callers pass that catalogue in. This module does
not read prices off the request.
"""
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Any, Optional, List
from enum import Enum

from app.services.catalogue import CLIENT_MONEY_KEYS, launch_catalogue, money


class PricingType(str, Enum):
    """Pricing model types"""
    FIXED = "FIXED"
    HOURLY = "HOURLY"
    DURATION = "DURATION"
    SIZE = "SIZE"
    CUSTOM_OPTIONS = "CUSTOM_OPTIONS"
    PROVIDER_DEFINED = "PROVIDER_DEFINED"


class PricingResult:
    """Result of price calculation"""
    
    def __init__(
        self,
        base_price: Decimal,
        commission_percent: Decimal,
        commission_amount: Decimal,
        provider_gross: Decimal,
        total_to_pay: Decimal,
        breakdown: Dict[str, Any],
        travel_fee: Decimal = Decimal("0"),
        booking_fee: Decimal = Decimal("0"),
        requires_quote: bool = False,
        catalogue_version: int = 1,
    ):
        self.base_price = base_price
        self.commission_percent = commission_percent
        self.commission_amount = commission_amount
        self.provider_gross = provider_gross
        self.total_to_pay = total_to_pay
        self.breakdown = breakdown
        self.travel_fee = travel_fee
        self.booking_fee = booking_fee
        self.requires_quote = requires_quote
        self.catalogue_version = catalogue_version
        self.customer_total = total_to_pay
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "base_price": str(self.base_price),
            "commission_amount": str(self.commission_amount),
            "commission_percent": str(self.commission_percent),
            "provider_gross": str(self.provider_gross),
            "total_to_pay": str(self.total_to_pay),
            "travel_fee": str(self.travel_fee),
            "booking_fee": str(self.booking_fee),
            "customer_total": str(self.customer_total),
            "requires_quote": self.requires_quote,
            "catalogue_version": self.catalogue_version,
            "breakdown": self.breakdown,
        }


class PriceRange:
    """Recommended price range for provider-defined services"""
    
    def __init__(self, min_price: Decimal, max_price: Decimal, description: Optional[str] = None):
        self.min_price = min_price
        self.max_price = max_price
        self.description = description
    
    def to_dict(self) -> Dict[str, str]:
        """Convert to dictionary"""
        return {
            "min_price": str(self.min_price),
            "max_price": str(self.max_price),
            "description": self.description or "",
        }


class PricingEngine:
    """Dynamic pricing engine supporting multiple pricing models"""
    
    def __init__(self, default_commission_percent: str = "15"):
        self.default_commission_percent = Decimal(default_commission_percent)
    
    def calculate_price(
        self,
        pricing_type: str,
        booking_details: Dict[str, Any],
        provider_price: Optional[str] = None,
        pricing_rules: Optional[List[Dict[str, Any]]] = None,
        category_name: Optional[str] = None,
        catalogue: Optional[Dict[str, Any]] = None,
        provider_type: str = "independent",
    ) -> PricingResult:
        """
        Calculate price based on service type and booking details
        
        Args:
            pricing_type: Type of pricing (FIXED, HOURLY, SIZE, etc.)
            booking_details: Service-specific details from booking
            provider_price: Provider's fixed price (for FIXED/PROVIDER_DEFINED)
            pricing_rules: Algorithmic pricing rules for SIZE/DURATION models
            category_name: Service category for context
        
        Returns:
            PricingResult with breakdown
        """
        catalogue = catalogue or launch_catalogue()
        details = {key: value for key, value in (booking_details or {}).items() if key not in CLIENT_MONEY_KEYS}
        kind = self._kind(category_name, details)
        if kind == "domestic":
            return self._calculate_cleaning_price(details, catalogue, provider_type)
        if kind == "car_wash":
            return self._calculate_car_wash_price(details, catalogue, provider_type, provider_price)
        if kind == "cosmetics":
            return self._calculate_cosmetic(details, catalogue, provider_type, provider_price)

        if pricing_type == PricingType.FIXED.value:
            return self._calculate_fixed(provider_price)
        
        elif pricing_type == PricingType.HOURLY.value:
            return self._calculate_hourly(booking_details, provider_price)
        
        elif pricing_type == PricingType.DURATION.value:
            return self._calculate_duration(booking_details, pricing_rules)
        
        elif pricing_type == PricingType.SIZE.value:
            return self._calculate_size_based(booking_details, pricing_rules)
        
        elif pricing_type == PricingType.PROVIDER_DEFINED.value:
            return self._calculate_provider_defined(booking_details, provider_price)
        
        else:
            raise ValueError(f"Unknown pricing type: {pricing_type}")

    def _kind(self, category_name: Optional[str], details: Dict[str, Any]) -> Optional[str]:
        cat = (category_name or "").lower()
        # Category wins. The booking form keeps vehicle and clean fields together,
        # so a stray vehicle_type must not turn a domestic job into a car wash.
        if any(word in cat for word in ("cosmetic", "beauty", "groom")):
            return "cosmetics"
        if "car wash" in cat or cat.strip() in {"car", "cars"}:
            return "car_wash"
        if any(word in cat for word in ("domestic", "clean")):
            return "domestic"
        if details.get("service_key"):
            return "cosmetics"
        if details.get("clean_type"):
            return "domestic"
        if details.get("vehicle_type"):
            return "car_wash"
        return None

    def _quote(self, catalogue: dict, provider_type: str, breakdown: dict, indicative: str = "0") -> PricingResult:
        breakdown["requires_quote"] = True
        breakdown["indicative_from"] = indicative
        breakdown["approval_rule"] = "The customer must approve any change to this quote before the work is done."
        return self._apply_commission(
            Decimal("0"),
            breakdown,
            commission_percent=self._rate(catalogue, provider_type),
            booking_fee=Decimal("0"),
            requires_quote=True,
            catalogue_version=int(catalogue.get("version") or 1),
        )

    def _rate(self, catalogue: dict, provider_type: str) -> Decimal:
        commercial = catalogue.get("commercial") or {}
        key = "business_commission_percent" if provider_type == "business" else "independent_commission_percent"
        raw = commercial.get(key)
        return Decimal(str(raw)) if raw is not None else self.default_commission_percent

    def _fee(self, catalogue: dict) -> Decimal:
        return money((catalogue.get("commercial") or {}).get("booking_fee") or "0")

    def _travel(self, details: Dict[str, Any], catalogue: dict) -> tuple[Decimal, bool, str]:
        """Road distance only. A straight-line `distance_km` is ignored."""
        if "road_distance_km" not in details or details.get("road_distance_km") in (None, ""):
            note = "not_supplied"
            if details.get("distance_km") not in (None, ""):
                note = "straight_line_ignored"
            return Decimal("0"), False, note
        km = Decimal(str(details["road_distance_km"]))
        if km < 0:
            raise ValueError("Road distance cannot be negative")
        bands = list((catalogue.get("commercial") or {}).get("travel_bands") or [])
        bands.sort(key=lambda band: Decimal(str(band["max_km"])))
        for band in bands:
            if km <= Decimal(str(band["max_km"])):
                return money(band["fee"]), False, "banded"
        return Decimal("0"), True, "outside_radius"

    def _clamp(self, suggested: Decimal, raw: str, catalogue: dict) -> Decimal:
        ratio = (catalogue.get("commercial") or {}).get("provider_price_ratio") or ["0.5", "2"]
        price = money(raw)
        low = money(suggested * Decimal(str(ratio[0])))
        high = money(suggested * Decimal(str(ratio[1])))
        if price < low or price > high:
            raise ValueError(f"Provider price must be between {low} and {high}")
        return price

    def _addon_sum(self, selected, priced: list) -> tuple[Decimal, dict, bool]:
        wanted = []
        for item in selected or []:
            if isinstance(item, str):
                wanted.append(item)
            elif isinstance(item, dict):
                key = item.get("type") or item.get("key")
                if key:
                    wanted.append(str(key))
        table = {row["key"]: row for row in priced}
        total = Decimal("0")
        detail = {}
        quote = False
        for key in wanted:
            row = table.get(key)
            if not row:
                continue
            if row.get("quote"):
                quote = True
                detail[key] = f"from {row['price']}"
                continue
            amount = money(row["price"])
            total += amount
            detail[key] = str(amount)
        return total, detail, quote
    
    def _calculate_fixed(self, provider_price: str) -> PricingResult:
        """Fixed price model"""
        base_price = Decimal(provider_price)
        return self._apply_commission(base_price, {"type": "fixed_price"})
    
    def _calculate_hourly(
        self,
        booking_details: Dict[str, Any],
        provider_price: str
    ) -> PricingResult:
        """Hourly pricing"""
        hours = Decimal(booking_details.get("duration_hours", "1"))
        hourly_rate = Decimal(provider_price)
        base_price = hours * hourly_rate
        return self._apply_commission(base_price, {
            "type": "hourly",
            "hourly_rate": str(hourly_rate),
            "hours": str(hours),
        })
    
    def _calculate_duration(
        self,
        booking_details: Dict[str, Any],
        pricing_rules: Optional[List[Dict[str, Any]]]
    ) -> PricingResult:
        """Duration-based pricing (e.g., personal training sessions)"""
        duration = booking_details.get("duration_minutes", 60)
        
        if not pricing_rules:
            # Default fallback
            return self._apply_commission(Decimal("300"), {"type": "duration_default"})
        
        # Find matching rule
        for rule in pricing_rules:
            conditions = rule.get("rule_conditions", {})
            if conditions.get("duration_minutes") == duration:
                base_price = Decimal(rule.get("base_price", "300"))
                return self._apply_commission(base_price, {
                    "type": "duration",
                    "duration_minutes": duration,
                    "rule_name": rule.get("rule_name"),
                })
        
        # Default to first rule or fallback
        if pricing_rules:
            base_price = Decimal(pricing_rules[0].get("base_price", "300"))
        else:
            base_price = Decimal("300")
        
        return self._apply_commission(base_price, {"type": "duration_fallback"})
    
    def _calculate_size_based(
        self,
        booking_details: Dict[str, Any],
        pricing_rules: Optional[List[Dict[str, Any]]]
    ) -> PricingResult:
        """Size-based pricing (flexible for various services)"""
        size = booking_details.get("size", "standard")
        
        if not pricing_rules:
            base_price = Decimal("300")
        else:
            # Find matching rule
            matching_rule = None
            for rule in pricing_rules:
                conditions = rule.get("rule_conditions", {})
                if conditions.get("size") == size:
                    matching_rule = rule
                    break
            
            if matching_rule:
                base_price = Decimal(matching_rule.get("base_price", "300"))
            else:
                base_price = Decimal(pricing_rules[0].get("base_price", "300")) if pricing_rules else Decimal("300")
        
        return self._apply_commission(base_price, {"type": "size_based", "size": size})
    
    def _calculate_cleaning_price(self, details: Dict[str, Any], catalogue: dict, provider_type: str) -> PricingResult:
        """Hours × rate × clean-type multiplier, then add-ons, then the recurring discount."""
        domestic = catalogue["domestic"]
        clean = str(details.get("clean_type") or "standard").lower().replace("-", "_").replace(" ", "_")
        clean = {"movein": "move_in", "moveout": "move_out", "postconstruction": "post_construction", "deep_clean": "deep"}.get(clean, clean)
        if clean in set(domestic.get("quote_types") or []):
            return self._quote(catalogue, provider_type, {
                "type": "domestic_quote",
                "currency": "ZAR",
                "clean_type": clean,
                "reason": "Post-construction cleaning is quoted from the property. The standard price is not applied.",
            })

        bedrooms = self._beds(details.get("bedrooms", 2))
        bathrooms = self._baths(details.get("bathrooms", 1))
        if bedrooms >= 5:
            return self._quote(catalogue, provider_type, {
                "type": "domestic_quote",
                "currency": "ZAR",
                "clean_type": clean,
                "bedrooms": bedrooms,
                "reason": "Five or more bedrooms need a custom estimate.",
            }, indicative=str(domestic.get("five_plus_from") or "650"))

        hours = self._domestic_hours(bedrooms, bathrooms, domestic)
        areas = details.get("living_areas") or []
        if not isinstance(areas, list):
            areas = []
        areas = [str(area) for area in areas][:8]
        pets = str(details.get("pets", "")).lower() in {"1", "true", "yes", "y"}
        hours += Decimal(str(domestic.get("living_area_hours") or "0")) * len(areas)
        if pets:
            hours += Decimal(str(domestic.get("pet_hours") or "0"))
        rate = money(domestic["hourly_rate"])
        multiplier = Decimal(str((domestic.get("multipliers") or {}).get(clean, "1")))
        base = (hours * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        scaled = (base * multiplier).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        addon_total, addon_detail, _quote_addon = self._addon_sum(details.get("add_ons"), domestic.get("addons") or [])
        materials = Decimal("0")
        if str(details.get("materials") or "customer").lower() == "provider":
            materials = money(domestic.get("provider_materials_fee") or "0")
        frequency = str(details.get("frequency") or "once_off").lower().replace("-", "_").replace(" ", "_")
        frequency = {"once": "once_off", "onceoff": "once_off", "biweekly": "fortnightly"}.get(frequency, frequency)
        discount = Decimal(str((domestic.get("discounts") or {}).get(frequency, "0")))
        subtotal = scaled + addon_total + materials
        service = money(subtotal * (Decimal("1") - discount))
        travel, outside, travel_note = self._travel(details, catalogue)
        requires_quote = outside
        breakdown = {
            "type": "domestic_hours",
            "currency": "ZAR",
            "formula": "(hours × hourly rate × multiplier + add-ons + materials) × (1 - recurring discount)",
            "clean_type": clean,
            "bedrooms": bedrooms,
            "bathrooms": bathrooms,
            "property_type": details.get("property_type") or "house",
            "estimated_hours": str(hours),
            "hourly_rate": str(rate),
            "base_before_multiplier": str(base),
            "multiplier": str(multiplier),
            "addons": addon_detail,
            "addon_total": str(money(addon_total)),
            "materials_fee": str(materials),
            "frequency": frequency,
            "recurring_discount": str(discount),
            "property_size": details.get("property_size"),
            "living_areas": areas,
            "pets": pets,
            "travel_note": travel_note,
            "approval_rule": "The customer must approve any material change to this scope or price before extra work.",
        }
        return self._apply_commission(
            service,
            breakdown,
            commission_percent=self._rate(catalogue, provider_type),
            travel=travel,
            booking_fee=Decimal("0") if requires_quote and service == 0 else self._fee(catalogue),
            requires_quote=requires_quote,
            catalogue_version=int(catalogue.get("version") or 1),
        )

    def _beds(self, value: Any) -> int:
        text = str(value).strip().lower()
        if text in {"studio", "bachelor", "0"}:
            return 0
        if text.startswith("5"):
            return 5
        return int(text)

    def _baths(self, value: Any) -> int:
        text = str(value).strip().lower().replace("+", "")
        return max(int(text or "1"), 1)

    def _domestic_hours(self, bedrooms: int, bathrooms: int, domestic: dict) -> Decimal:
        rows = domestic.get("hours") or []
        for row in rows:
            if int(row["bedrooms"]) == bedrooms and int(row["bathrooms"]) == bathrooms:
                return Decimal(str(row["hours"]))
        same = [row for row in rows if int(row["bedrooms"]) == bedrooms]
        if not same:
            raise ValueError("No hour estimate for this property. Ask for a quote.")
        closest = min(same, key=lambda row: abs(int(row["bathrooms"]) - bathrooms))
        delta = bathrooms - int(closest["bathrooms"])
        extra = Decimal(str(domestic.get("extra_bathroom_hours") or "0"))
        return Decimal(str(closest["hours"])) + (extra * Decimal(delta))

    def _calculate_car_wash_price(
        self,
        details: Dict[str, Any],
        catalogue: dict,
        provider_type: str,
        provider_price: Optional[str] = None,
    ) -> PricingResult:
        wash = catalogue["car_wash"]
        vehicle = str(details.get("vehicle_type") or "sedan").lower()
        vehicle = {"hatch": "hatchback", "luxury_oversized": "luxury"}.get(vehicle, vehicle)
        package = str(details.get("package") or "full").lower()
        package = {"standard": "full", "valet": "premium", "executive": "premium"}.get(package, package)
        if vehicle in set(wash.get("quote_vehicles") or []):
            return self._quote(catalogue, provider_type, {
                "type": "car_wash_quote",
                "currency": "ZAR",
                "vehicle_type": vehicle,
                "package": package,
                "reason": "Luxury and oversized vehicles are quoted by the provider.",
            })
        chosen = next((row for row in wash.get("packages") or [] if row["key"] == package), None)
        if not chosen or vehicle not in (chosen.get("prices") or {}):
            raise ValueError("Choose a vehicle and a wash package")
        suggested = money(chosen["prices"][vehicle])
        base = self._clamp(suggested, provider_price, catalogue) if provider_price else suggested
        addon_total, addon_detail, addon_quote = self._addon_sum(details.get("add_ons"), wash.get("addons") or [])
        service = money(base + addon_total)
        travel, outside, travel_note = self._travel(details, catalogue)
        breakdown = {
            "type": "car_wash_packages",
            "currency": "ZAR",
            "vehicle_type": vehicle,
            "package": package,
            "package_price": str(base),
            "sir_package_price": str(suggested),
            "ser_package_price": str(suggested),
            "includes": chosen.get("includes") or [],
            "addons": addon_detail,
            "addon_total": str(money(addon_total)),
            "travel_note": travel_note,
            "approval_rule": "The customer must approve any material change to this scope or price before extra work.",
        }
        if addon_quote:
            breakdown["quoted_extras"] = "Some extras are quoted and are not included in the total."
        return self._apply_commission(
            service,
            breakdown,
            commission_percent=self._rate(catalogue, provider_type),
            travel=travel,
            booking_fee=self._fee(catalogue),
            requires_quote=bool(addon_quote or outside),
            catalogue_version=int(catalogue.get("version") or 1),
        )

    def _calculate_cosmetic(
        self,
        details: Dict[str, Any],
        catalogue: dict,
        provider_type: str,
        provider_price: Optional[str] = None,
    ) -> PricingResult:
        cosmetics = catalogue["cosmetics"]
        key = details.get("service_key")
        item = None
        group = None
        for name, rows in (cosmetics.get("categories") or {}).items():
            for row in rows:
                if row["key"] == key:
                    item = row
                    group = name
                    break
        if not item or item.get("active") is False:
            raise ValueError("Choose an active service")
        suggested = money(item["price"])
        explicit_min = item.get("min_price")
        explicit_max = item.get("max_price")
        if provider_price:
            price = money(provider_price)
            if explicit_min is not None or explicit_max is not None:
                low = money(explicit_min if explicit_min is not None else "0")
                high = money(explicit_max if explicit_max is not None else "999999")
                if price < low or price > high:
                    raise ValueError(f"Provider price must be between {low} and {high}")
            else:
                price = self._clamp(suggested, provider_price, catalogue)
        else:
            price = suggested
        extras = []
        for extra in details.get("extras") or []:
            extra_key = extra if isinstance(extra, str) else extra.get("key")
            extras.append(extra_key)
        allowed_extras = [
            row for row in (cosmetics.get("variation_extras") or [])
            if not row.get("groups") or group in row.get("groups")
        ]
        extra_total, extra_detail, extra_quote = self._addon_sum(extras, allowed_extras)
        # Variation answers are stored for the provider. They change the price only when listed as extras.
        service = money(price + extra_total)
        mobile = group in set(cosmetics.get("mobile_groups") or []) and bool(details.get("mobile"))
        travel = Decimal("0")
        outside = False
        travel_note = "not_applicable"
        if mobile:
            travel, outside, travel_note = self._travel(details, catalogue)
        requires_quote = bool(item.get("quote") or extra_quote or outside)
        breakdown = {
            "type": "cosmetic_menu",
            "currency": "ZAR",
            "group": group,
            "service_key": key,
            "service_name": item["name"],
            "duration_minutes": item.get("duration_minutes"),
            "menu_price": str(price),
            "sir_price": str(suggested),
            "ser_price": str(suggested),
            "provider_priced": bool(provider_price),
            "variations": {k: details.get(k) for k in (
                "hair_length", "hair_thickness", "complexity", "hair_supplied_by",
                "nail_length", "nail_shape", "finish", "lash_set", "removal_required",
                "event_type",
            ) if details.get(k)},
            "extras": extra_detail,
            "extra_total": str(money(extra_total)),
            "travel_note": travel_note,
            "quote": requires_quote,
            "approval_rule": "The customer must approve any material change to this scope or price before extra work.",
        }
        return self._apply_commission(
            service,
            breakdown,
            commission_percent=self._rate(catalogue, provider_type),
            travel=travel,
            booking_fee=self._fee(catalogue),
            requires_quote=requires_quote,
            catalogue_version=int(catalogue.get("version") or 1),
        )


    def _calculate_provider_defined(
        self,
        booking_details: Dict[str, Any],
        provider_price: Optional[str] = None
    ) -> PricingResult:
        """Provider-defined pricing with optional range validation"""
        if provider_price:
            base_price = Decimal(provider_price)
        else:
            # Fallback to booking-provided price
            base_price = Decimal(booking_details.get("provider_set_price", "300"))
        
        return self._apply_commission(base_price, {
            "type": "provider_defined",
            "provider_set_price": str(base_price),
        })
    
    def _apply_commission(
        self,
        base_price: Decimal,
        breakdown: Dict[str, Any],
        commission_percent: Optional[Decimal] = None,
        travel: Decimal = Decimal("0"),
        booking_fee: Decimal = Decimal("0"),
        requires_quote: bool = False,
        catalogue_version: int = 1,
    ) -> PricingResult:
        """Commission is on the service value only. Travel is passed to the provider. The booking fee is SER's."""
        rate = commission_percent if commission_percent is not None else self.default_commission_percent
        base_price = money(base_price)
        travel = money(travel)
        booking_fee = money(booking_fee)
        commission_amount = money(base_price * (rate / Decimal("100")))
        provider_gross = money(base_price - commission_amount + travel)
        customer_total = money(base_price + travel + booking_fee)
        breakdown["commission_percent"] = str(rate)
        breakdown["commission_amount"] = str(commission_amount)
        breakdown["provider_gross"] = str(provider_gross)
        breakdown["travel_fee"] = str(travel)
        breakdown["booking_fee"] = str(booking_fee)
        breakdown["customer_total"] = str(customer_total)
        return PricingResult(
            base_price=base_price,
            commission_percent=rate,
            commission_amount=commission_amount,
            provider_gross=provider_gross,
            total_to_pay=customer_total,
            breakdown=breakdown,
            travel_fee=travel,
            booking_fee=booking_fee,
            requires_quote=requires_quote,
            catalogue_version=catalogue_version,
        )
    
    def get_recommended_price_range(
        self,
        service_name: str,
        category_name: Optional[str] = None,
        booking_details: Optional[Dict[str, Any]] = None
    ) -> PriceRange:
        """
        Get recommended price range for provider-defined services in ZAR (South Africa).
        
        Args:
            service_name: Name of the service (e.g., "Haircut", "Personal Training")
            category_name: Service category (e.g., "Beauty", "Fitness")
            booking_details: Service-specific details for context
            
        Returns:
            PriceRange with min and max recommended prices in ZAR
        """
        service_lower = service_name.lower()
        category_lower = (category_name or "").lower()
        
        # Beauty & personal care services (ZAR pricing for South Africa)
        if "haircut" in service_lower:
            return PriceRange(Decimal("150"), Decimal("350"), "Classic haircut, 30-45 minutes")
        elif "styling" in service_lower or "braid" in service_lower:
            return PriceRange(Decimal("200"), Decimal("600"), "Hair styling, varies by complexity")
        elif "nail" in service_lower:
            return PriceRange(Decimal("120"), Decimal("300"), "Nail service, 45-60 minutes")
        elif "lash" in service_lower or "eyelash" in service_lower:
            return PriceRange(Decimal("150"), Decimal("400"), "Lash service, 60-90 minutes")
        elif "makeup" in service_lower:
            return PriceRange(Decimal("200"), Decimal("500"), "Makeup application, 60 minutes")
        elif "massage" in service_lower or "spa" in service_lower:
            # Duration matters for massage
            duration = booking_details.get("duration_minutes", 60) if booking_details else 60
            if duration <= 30:
                return PriceRange(Decimal("150"), Decimal("300"), "30-minute massage")
            elif duration <= 60:
                return PriceRange(Decimal("250"), Decimal("500"), "60-minute massage")
            else:
                return PriceRange(Decimal("350"), Decimal("700"), "90+ minute massage")
        
        # Personal training (ZAR pricing for South Africa)
        elif category_lower == "fitness" or category_lower == "personal training" or "trainer" in service_lower or "training" in service_lower or "bodyweight" in service_lower:
            # Duration matters
            duration = booking_details.get("duration_minutes", 60) if booking_details else 60
            if duration <= 30:
                return PriceRange(Decimal("150"), Decimal("300"), "30-minute session")
            elif duration <= 60:
                return PriceRange(Decimal("250"), Decimal("500"), "60-minute session")
            else:
                return PriceRange(Decimal("350"), Decimal("700"), "90+ minute session")
        
        # Default range for unknown provider-defined services (ZAR)
        return PriceRange(Decimal("150"), Decimal("800"), "Custom service pricing")


# Default pricing engine instance
pricing_engine = PricingEngine()
