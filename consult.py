from __future__ import annotations

import re
import time
from pathlib import Path
from threading import Lock
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator
from starlette.staticfiles import StaticFiles


ROOT = Path(__file__).resolve().parent
ASSET_DIR = ROOT / "static"
CONSULT_TEMPLATE_PATH = ASSET_DIR / "consult.html"
CONSULT_TEMPLATE = CONSULT_TEMPLATE_PATH.read_text(encoding="utf-8")
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "LuminaCXR/1.0 (+https://github.com/Majhinav/lumina-cxr)"
NOMINATIM_CACHE_TTL = 7 * 24 * 60 * 60
OVERPASS_CACHE_TTL = 5 * 60
MIN_REQUEST_INTERVAL = 1.1
MAX_CACHE_ENTRIES = 512
RESPIRATORY_TERMS = re.compile(
    r"pulmon|respiratory|chest|lung|thoracic|tuberculosis|\btb\b",
    re.IGNORECASE,
)

router = APIRouter()
router.mount(
    "/consult-assets",
    StaticFiles(directory=ASSET_DIR),
    name="consult-assets",
)

_CACHE_LOCK = Lock()
_GEOCODE_CACHE: dict[str, tuple[float, Any]] = {}
_OVERPASS_CACHE: dict[str, tuple[float, Any]] = {}
_LAST_REQUEST_TIME = {"nominatim": 0.0, "overpass": 0.0}


class GeocodeRequest(BaseModel):
    query: str = Field(min_length=2, max_length=120)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if len(normalized) < 2:
            raise ValueError("Enter at least two non-space characters.")
        return normalized


class NearbyRequest(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    radius_m: int = Field(default=15000, ge=10000, le=15000)


def _cached_fetch(
    *,
    cache: dict[str, tuple[float, Any]],
    key: str,
    ttl: int,
    service: str,
    fetch: Any,
) -> Any:
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = cache.get(key)
        if cached and now - cached[0] < ttl:
            return cached[1]

        delay = MIN_REQUEST_INTERVAL - (
            now - _LAST_REQUEST_TIME[service]
        )
        if delay > 0:
            time.sleep(delay)
        _LAST_REQUEST_TIME[service] = time.monotonic()
        result = fetch()
        cache[key] = (time.monotonic(), result)
        while len(cache) > MAX_CACHE_ENTRIES:
            cache.pop(next(iter(cache)))
        return result


def _get_json(url: str, *, params: dict[str, str]) -> Any:
    try:
        with httpx.Client(
            timeout=15,
            headers={
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        ) as client:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"OpenStreetMap geocoding returned HTTP {exc.response.status_code}. Try again later.",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail="OpenStreetMap geocoding is temporarily unavailable.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail="OpenStreetMap geocoding returned an invalid response.",
        ) from exc


def _post_overpass(query: str) -> Any:
    try:
        with httpx.Client(
            timeout=30,
            headers={
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        ) as client:
            response = client.post(OVERPASS_URL, data={"data": query})
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Overpass returned HTTP {exc.response.status_code}. Try again later.",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail="The OpenStreetMap facility search is temporarily unavailable.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail="Overpass returned an invalid response.",
        ) from exc


def _address_from_tags(tags: dict[str, Any]) -> str:
    full_address = tags.get("addr:full")
    if isinstance(full_address, str) and full_address.strip():
        return full_address.strip()

    street = " ".join(
        part.strip()
        for part in (tags.get("addr:housenumber"), tags.get("addr:street"))
        if isinstance(part, str) and part.strip()
    )
    parts = [street] if street else []
    for key in ("addr:suburb", "addr:city", "addr:town", "addr:village", "addr:postcode", "addr:country"):
        value = tags.get(key)
        if isinstance(value, str) and value.strip() and value.strip() not in parts:
            parts.append(value.strip())
    return ", ".join(parts) or "Not available"


def _normalize_overpass_element(element: dict[str, Any]) -> dict[str, Any] | None:
    tags = element.get("tags")
    if not isinstance(tags, dict):
        return None

    position = element.get("center", element)
    if not isinstance(position, dict):
        return None
    try:
        lat = float(position["lat"])
        lon = float(position["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return None

    element_type = element.get("type")
    element_id = element.get("id")
    if element_type not in {"node", "way", "relation"} or not isinstance(
        element_id, int
    ):
        return None

    healthcare_speciality = tags.get("healthcare:speciality")
    if not isinstance(healthcare_speciality, str) or not healthcare_speciality.strip():
        healthcare_speciality = "Not available"
    else:
        healthcare_speciality = healthcare_speciality.strip()

    department = tags.get("department")
    if not isinstance(department, str) or not department.strip():
        department = "Not available"
    else:
        department = department.strip()

    searchable_tags = " ".join(
        str(tags.get(key, ""))
        for key in (
            "name",
            "healthcare:speciality",
            "description",
            "department",
        )
    )
    website = tags.get("website") or tags.get("contact:website") or tags.get("url")
    if not isinstance(website, str) or not website.startswith(("https://", "http://")):
        website = "Not available"

    phone = tags.get("phone") or tags.get("contact:phone")
    if not isinstance(phone, str) or not phone.strip():
        phone = "Not available"

    return {
        "id": f"{element_type}/{element_id}",
        "name": tags.get("name") if isinstance(tags.get("name"), str) else "Not available",
        "category": tags.get("amenity") or tags.get("healthcare") or "Not available",
        "address": _address_from_tags(tags),
        "healthcare_speciality": healthcare_speciality,
        "department": department,
        "phone": phone.strip() if phone != "Not available" else phone,
        "website": website,
        "lat": lat,
        "lon": lon,
        "respiratory_match": bool(RESPIRATORY_TERMS.search(searchable_tags)),
        "osm_url": f"https://www.openstreetmap.org/{element_type}/{element_id}",
    }


@router.get("/consult", response_class=HTMLResponse)
def consult_page() -> HTMLResponse:
    return HTMLResponse(CONSULT_TEMPLATE, headers={"Cache-Control": "no-store"})


@router.post("/api/consult/geocode")
def geocode_location(request: GeocodeRequest) -> dict[str, Any]:
    key = request.query.casefold()
    results = _cached_fetch(
        cache=_GEOCODE_CACHE,
        key=key,
        ttl=NOMINATIM_CACHE_TTL,
        service="nominatim",
        fetch=lambda: _get_json(
            NOMINATIM_URL,
            params={
                "q": request.query,
                "format": "jsonv2",
                "limit": "1",
            },
        ),
    )
    if not isinstance(results, list) or not results:
        return {"location": None}

    result = results[0]
    if not isinstance(result, dict):
        raise HTTPException(
            status_code=502,
            detail="OpenStreetMap geocoding returned an invalid location.",
        )
    try:
        lat = float(result["lat"])
        lon = float(result["lon"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail="OpenStreetMap geocoding returned invalid coordinates.",
        ) from exc
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise HTTPException(
            status_code=502,
            detail="OpenStreetMap geocoding returned out-of-range coordinates.",
        )
    return {
        "location": {
            "lat": lat,
            "lon": lon,
            "display_name": result.get("display_name", "Not available"),
        }
    }


@router.post("/api/consult/nearby")
def nearby_facilities(request: NearbyRequest) -> dict[str, Any]:
    lat = f"{request.lat:.6f}"
    lon = f"{request.lon:.6f}"
    query = f"""[out:json][timeout:25];
(
  nwr(around:{request.radius_m},{lat},{lon})["amenity"~"^(hospital|clinic|doctors)$"];
  nwr(around:{request.radius_m},{lat},{lon})["healthcare"~"^(hospital|clinic)$"];
);
out center;
"""
    key = f"{round(request.lat, 4)}:{round(request.lon, 4)}:{request.radius_m}"
    response = _cached_fetch(
        cache=_OVERPASS_CACHE,
        key=key,
        ttl=OVERPASS_CACHE_TTL,
        service="overpass",
        fetch=lambda: _post_overpass(query),
    )
    elements = response.get("elements") if isinstance(response, dict) else None
    if not isinstance(elements, list):
        raise HTTPException(
            status_code=502,
            detail="Overpass returned an invalid facility list.",
        )

    facilities = [
        facility
        for element in elements
        if isinstance(element, dict)
        if (facility := _normalize_overpass_element(element)) is not None
    ]
    return {"facilities": facilities, "radius_m": request.radius_m}
