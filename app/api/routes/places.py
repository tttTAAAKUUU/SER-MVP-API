"""Google Places address lookup for every SER app."""
from typing import Optional

import httpx
from fastapi import APIRouter, Query

from app.core.config import settings

router = APIRouter(prefix="/api/places", tags=["places"])

AUTOCOMPLETE = "https://maps.googleapis.com/maps/api/place/autocomplete/json"
DETAILS = "https://maps.googleapis.com/maps/api/place/details/json"


def _key() -> str:
    return (settings.google_maps_api_key or "").strip()


@router.get("/status")
async def places_status():
    return {"enabled": bool(_key())}


@router.get("/autocomplete")
async def autocomplete(q: str = Query("", min_length=0), session: Optional[str] = None):
    query = q.strip()
    key = _key()
    if not key or len(query) < 3:
        return {"enabled": bool(key), "predictions": []}
    params = {
        "input": query,
        "key": key,
        "components": "country:za",
        "language": "en",
    }
    if session:
        params["sessiontoken"] = session
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(AUTOCOMPLETE, params=params)
        data = response.json() if response.status_code < 400 else {}
    except Exception:
        return {"enabled": True, "predictions": []}
    predictions = []
    for row in data.get("predictions") or []:
        predictions.append({
            "place_id": row.get("place_id"),
            "description": row.get("description"),
            "main_text": (row.get("structured_formatting") or {}).get("main_text"),
            "secondary_text": (row.get("structured_formatting") or {}).get("secondary_text"),
        })
    return {"enabled": True, "predictions": predictions}


@router.get("/details")
async def details(place_id: str = Query(..., min_length=3), session: Optional[str] = None):
    key = _key()
    if not key:
        return {"enabled": False}
    params = {
        "place_id": place_id,
        "key": key,
        "fields": "formatted_address,geometry,address_component",
        "language": "en",
    }
    if session:
        params["sessiontoken"] = session
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(DETAILS, params=params)
        data = response.json() if response.status_code < 400 else {}
    except Exception:
        return {"enabled": True}
    result = data.get("result") or {}
    location = ((result.get("geometry") or {}).get("location") or {})
    suburb = ""
    city = ""
    for component in result.get("address_components") or []:
        types = component.get("types") or []
        if "sublocality" in types or "sublocality_level_1" in types or "neighborhood" in types:
            suburb = suburb or component.get("long_name") or ""
        if "locality" in types:
            city = component.get("long_name") or city
    return {
        "enabled": True,
        "address": result.get("formatted_address") or "",
        "latitude": str(location.get("lat")) if location.get("lat") is not None else None,
        "longitude": str(location.get("lng")) if location.get("lng") is not None else None,
        "suburb": suburb,
        "city": city,
    }
