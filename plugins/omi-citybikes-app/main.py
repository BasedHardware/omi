"""Omi CityBikes Global Micro-Mobility & Transit Integration App.

Provides voice-optimized chat tools for locating bike-share networks, finding
nearby stations, checking real-time available bikes and empty docks across 800+
networks in 400+ cities worldwide using the CityBikes API (api.citybik.es).
"""

from collections import OrderedDict
import logging
import math
import os
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import unicodedata
import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse

try:
    from .models import (
        ChatToolResponse,
        CityOverviewRequest,
        NearbyStationsRequest,
        SearchNetworksRequest,
        StationStatusRequest,
    )
except ImportError:
    from models import (
        ChatToolResponse,
        CityOverviewRequest,
        NearbyStationsRequest,
        SearchNetworksRequest,
        StationStatusRequest,
    )

BASE_API_URL = "https://api.citybik.es/v2"
API_TIMEOUT = 12.0
USER_AGENT = "OmiCityBikesApp/1.0 (https://github.com/BasedHardware/omi)"
logger = logging.getLogger(__name__)

# Caching Configuration
NETWORKS_CACHE_TTL = 3600.0  # 1 hour for network list
STATIONS_CACHE_TTL = 60.0    # 1 minute for live station availability
MAX_CACHE_ENTRIES = 500

_networks_cache: Optional[Tuple[float, List[Dict[str, Any]]]] = None
_stations_cache: OrderedDict[str, Tuple[float, Dict[str, Any]]] = OrderedDict()

# Rate Limiting Configuration
RATE_LIMIT_WINDOW_SECONDS = 60.0
RATE_LIMIT_MAX_REQUESTS = 60
MAX_RATE_LIMIT_CLIENTS = 5000
_rate_limit_records: Dict[str, List[float]] = {}
_last_rate_limit_cleanup: float = 0.0

# Trusted reverse proxies configured via environment (e.g. TRUSTED_PROXIES="10.0.0.1,172.16.0.1")
TRUSTED_PROXIES = set(
    ip.strip()
    for ip in os.getenv("TRUSTED_PROXIES", "").split(",")
    if ip.strip()
)


def _get_client_ip(request: Request) -> str:
    """Resolve client IP safely, only honoring X-Forwarded-For if directly forwarded by a trusted proxy."""
    direct_ip = request.client.host if request.client and request.client.host else "127.0.0.1"
    if direct_ip in TRUSTED_PROXIES:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return direct_ip


def check_rate_limit(request: Optional[Request]) -> bool:
    """Sliding-window rate limiter per client IP with bounded memory and proxy trust."""
    global _last_rate_limit_cleanup
    if request is None:
        return True

    client_ip = _get_client_ip(request)
    now = time.time()

    # Periodic cleanup of expired records to prevent unbounded memory growth
    if len(_rate_limit_records) >= MAX_RATE_LIMIT_CLIENTS or (now - _last_rate_limit_cleanup > RATE_LIMIT_WINDOW_SECONDS):
        expired = [
            k for k, timestamps in _rate_limit_records.items()
            if not timestamps or now - timestamps[-1] >= RATE_LIMIT_WINDOW_SECONDS
        ]
        for k in expired:
            _rate_limit_records.pop(k, None)
        _last_rate_limit_cleanup = now

        # Bound table size under heavy multi-IP load
        if len(_rate_limit_records) >= MAX_RATE_LIMIT_CLIENTS:
            overflow = len(_rate_limit_records) - MAX_RATE_LIMIT_CLIENTS + 200
            for k in list(_rate_limit_records.keys())[:overflow]:
                _rate_limit_records.pop(k, None)

    timestamps = [t for t in _rate_limit_records.get(client_ip, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
    if len(timestamps) >= RATE_LIMIT_MAX_REQUESTS:
        _rate_limit_records[client_ip] = timestamps
        return False

    timestamps.append(now)
    _rate_limit_records[client_ip] = timestamps
    return True


def clear_cache() -> None:
    """Flush memory caches (for test isolation)."""
    global _networks_cache
    _networks_cache = None
    _stations_cache.clear()


def clear_rate_limits() -> None:
    """Flush rate limit history (for test isolation)."""
    global _last_rate_limit_cleanup
    _rate_limit_records.clear()
    _last_rate_limit_cleanup = 0.0


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate the great-circle distance between two GPS coordinates in kilometers."""
    earth_radius_km = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return earth_radius_km * c


async def fetch_all_networks(client: httpx.AsyncClient) -> List[Dict[str, Any]]:
    """Fetch global bike networks list with 1-hour in-memory TTL caching."""
    global _networks_cache
    now = time.time()
    if _networks_cache is not None:
        cached_at, networks = _networks_cache
        if now - cached_at < NETWORKS_CACHE_TTL:
            return networks

    resp = await client.get(
        f"{BASE_API_URL}/networks",
        params={"fields": "id,name,location"},
        headers={"User-Agent": USER_AGENT},
    )
    if resp.status_code != 200:
        raise RuntimeError(f"CityBikes API error (HTTP {resp.status_code})")

    data = resp.json()
    networks = data.get("networks", [])
    _networks_cache = (now, networks)
    return networks


async def fetch_network_details(client: httpx.AsyncClient, network_id: str) -> Dict[str, Any]:
    """Fetch real-time station availability for a network with 60-second TTL caching and true LRU eviction."""
    now = time.time()
    if network_id in _stations_cache:
        cached_at, network_data = _stations_cache[network_id]
        if now - cached_at < STATIONS_CACHE_TTL:
            _stations_cache.move_to_end(network_id)
            return network_data

    resp = await client.get(
        f"{BASE_API_URL}/networks/{network_id}",
        headers={"User-Agent": USER_AGENT},
    )
    if resp.status_code == 404:
        raise KeyError(f"Bike network '{network_id}' not found.")
    if resp.status_code != 200:
        raise RuntimeError(f"CityBikes API error (HTTP {resp.status_code})")

    data = resp.json()
    network_data = data.get("network", {})
    if len(_stations_cache) >= MAX_CACHE_ENTRIES:
        _stations_cache.popitem(last=False)

    _stations_cache[network_id] = (now, network_data)
    _stations_cache.move_to_end(network_id)
    return network_data


app = FastAPI(
    title="Omi CityBikes Global Micro-Mobility App",
    description="Real-time bike-share intelligence across 800+ networks worldwide for Omi AI wearable.",
    version="1.0.0",
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Return clean ChatToolResponse on validation error."""
    first_error = exc.errors()[0]
    msg = first_error.get("msg", "Invalid request parameters.")
    loc = first_error.get("loc", [])
    field = loc[-1] if loc else "field"
    return JSONResponse(
        status_code=422,
        content={"error": f"Validation error on '{field}': {msg}", "result": None},
    )


@app.get("/", response_class=HTMLResponse)
async def root():
    """Service landing page and capability summary."""
    return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Omi CityBikes Integration App</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f172a; color: #f8fafc; margin: 0; padding: 2rem; }
        .container { max-width: 800px; margin: 0 auto; background: #1e293b; border-radius: 12px; padding: 2rem; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.3); }
        h1 { color: #38bdf8; margin-top: 0; }
        .badge { display: inline-block; background: #10b981; color: white; padding: 0.25rem 0.75rem; border-radius: 9999px; font-size: 0.875rem; font-weight: 600; }
        .tools { margin-top: 1.5rem; }
        .tool-card { background: #334155; border-radius: 8px; padding: 1rem; margin-bottom: 1rem; }
        .tool-name { font-weight: bold; color: #38bdf8; font-family: monospace; }
        code { background: #0f172a; padding: 0.2rem 0.4rem; border-radius: 4px; font-family: monospace; color: #f59e0b; }
    </style>
</head>
<body>
    <div class="container">
        <h1>Omi CityBikes Integration App <span class="badge">Active</span></h1>
        <p>Real-time micro-mobility and bike-share intelligence across 800+ networks in 400+ cities worldwide (Citi Bike NYC, Vélib' Paris, Santander Cycles London, BIXI Montreal, etc.).</p>

        <div class="tools">
            <h3>Registered Chat Tools:</h3>
            <div class="tool-card">
                <div class="tool-name">POST /tools/search_bike_networks</div>
                <p>Find bike-share networks by city, country, or brand name.</p>
                <div><code>"Find bike sharing in Paris"</code></div>
            </div>
            <div class="tool-card">
                <div class="tool-name">POST /tools/get_nearby_bike_stations</div>
                <p>Search stations by street name or GPS coordinates to find live available bikes.</p>
                <div><code>"Are there bikes available near Union Square?"</code></div>
            </div>
            <div class="tool-card">
                <div class="tool-name">POST /tools/check_bike_station_status</div>
                <p>Check detailed availability (bikes, empty docks, e-bikes) for a specific station.</p>
                <div><code>"Check status of Grand Central bike station"</code></div>
            </div>
            <div class="tool-card">
                <div class="tool-name">POST /tools/get_city_bike_overview</div>
                <p>Get citywide micro-mobility stats (total stations, active bikes, capacity ratio).</p>
                <div><code>"How many bikes are available across Barcelona right now?"</code></div>
            </div>
        </div>

        <p><small>Powered by the open CityBikes API (api.citybik.es) &middot; Manifest at <code>/.well-known/omi-tools.json</code></small></p>
    </div>
</body>
</html>"""


@app.get("/health")
async def health_check():
    """Health check endpoint for container orchestrators."""
    return {"status": "ok", "service": "omi-citybikes-app"}


@app.get("/.well-known/omi-tools.json")
async def omi_tools_manifest():
    """Official Omi tools discovery manifest."""
    return {
        "schema_version": "v1",
        "name": "CityBikes Global Micro-Mobility & Transit",
        "description": "Real-time bike-share intelligence: locate stations, check live available bikes and empty docks across 800+ networks in 400+ cities worldwide.",
        "tools": [
            {
                "name": "search_bike_networks",
                "description": "Search global bike-share systems by city name, country code, or network brand (e.g. 'New York', 'Paris', 'London', 'Citi Bike', 'Santander').",
                "endpoint": "/tools/search_bike_networks",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "City name, country, or system name to search for.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum results to return (1-20, default 5).",
                        },
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "get_nearby_bike_stations",
                "description": "Find bike stations in a network filtered by street/station name or sorted by GPS distance, showing real-time available bikes and empty docks.",
                "endpoint": "/tools/get_nearby_bike_stations",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "network_id": {
                            "type": "string",
                            "description": "CityBikes network ID (e.g. 'citi-bike-nyc', 'velib-metropole').",
                        },
                        "query": {
                            "type": "string",
                            "description": "Optional street or station name filter (e.g. 'Broadway', 'Central Park').",
                        },
                        "latitude": {
                            "type": "number",
                            "description": "Optional user latitude for distance sorting.",
                        },
                        "longitude": {
                            "type": "number",
                            "description": "Optional user longitude for distance sorting.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Number of stations to return (1-25, default 5).",
                        },
                    },
                    "required": ["network_id"],
                },
            },
            {
                "name": "check_bike_station_status",
                "description": "Check live real-time status of a specific station by name or ID, including available bikes, empty docks, and e-bikes.",
                "endpoint": "/tools/check_bike_station_status",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "network_id": {
                            "type": "string",
                            "description": "CityBikes network ID (e.g. 'citi-bike-nyc').",
                        },
                        "station_id_or_name": {
                            "type": "string",
                            "description": "Station ID or street name.",
                        },
                    },
                    "required": ["network_id", "station_id_or_name"],
                },
            },
            {
                "name": "get_city_bike_overview",
                "description": "Get high-level citywide bike transit statistics including total active stations, fleet size, available bikes, and top stations.",
                "endpoint": "/tools/get_city_bike_overview",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "city_or_network": {
                            "type": "string",
                            "description": "City name (e.g. 'Barcelona') or network ID (e.g. 'bicing').",
                        },
                    },
                    "required": ["city_or_network"],
                },
            },
        ],
    }


def fold(text: str) -> str:
    """Lowercase without accents, so "Montreal" finds "Montréal"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold().translate(str.maketrans("łøđ", "lod")))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def find_by_name(items: List[Dict[str, Any]], needle: str, name_of: Callable[[Dict[str, Any]], str]):
    """First item with exactly this name, else with this name before a comma, else one that contains it."""
    named = [(item, fold(name_of(item) or "")) for item in items]
    found = [item for item, name in named if name == needle]
    found += [item for item, name in named if name.split(",")[0] == needle]
    found += [item for item, name in named if needle in name]
    return found[0] if found else None


@app.post("/tools/search_bike_networks", response_model=ChatToolResponse)
async def search_bike_networks(request: SearchNetworksRequest, raw_request: Request):
    """Find bike-share networks by city, country, or system name."""
    if not check_rate_limit(raw_request):
        return JSONResponse(
            status_code=429,
            content={"error": "Rate limit exceeded (max 60 requests/minute). Please slow down.", "result": None},
        )

    q = fold(request.query)

    try:
        async with httpx.AsyncClient(timeout=API_TIMEOUT) as client:
            networks = await fetch_all_networks(client)

        matches = []
        for n in networks:
            name = n.get("name", "")
            loc = n.get("location", {})
            city = loc.get("city", "")
            country = loc.get("country", "")

            if (
                q in fold(name)
                or q in fold(city)
                or q in fold(country)
                or q == fold(n.get("id", ""))
            ):
                matches.append(n)

        if not matches:
            return ChatToolResponse(
                result=f"No bike-share networks found matching '{request.query}'."
            )

        limited = matches[: request.limit]
        lines = [f"Found {len(matches)} bike network(s) matching '{request.query}':\n"]
        for idx, n in enumerate(limited, 1):
            name = n.get("name", "Unknown Network")
            loc = n.get("location", {})
            city = loc.get("city", "Unknown City")
            country = loc.get("country", "")
            nid = n.get("id", "")
            loc_str = f"{city}, {country}".strip(", ")
            lines.append(f"{idx}. **{name}** ({loc_str})")
            lines.append(f"   - Network ID: `{nid}`")

        return ChatToolResponse(result="\n".join(lines))

    except Exception:
        logger.exception("Unexpected error while searching bike networks")
        return ChatToolResponse(
            error="Unable to search bike networks right now. Please try again later."
        )


@app.post("/tools/get_nearby_bike_stations", response_model=ChatToolResponse)
async def get_nearby_bike_stations(request: NearbyStationsRequest, raw_request: Request):
    """Search stations in a network filtered by name or sorted by GPS distance."""
    if not check_rate_limit(raw_request):
        return JSONResponse(
            status_code=429,
            content={"error": "Rate limit exceeded (max 60 requests/minute). Please slow down.", "result": None},
        )

    try:
        async with httpx.AsyncClient(timeout=API_TIMEOUT) as client:
            network_data = await fetch_network_details(client, request.network_id)

        stations = network_data.get("stations", [])
        if not stations:
            return ChatToolResponse(
                result=f"No stations found in network '{request.network_id}'."
            )

        # Filter by name query if provided (copy list to avoid mutating cached station objects)
        if request.query:
            sq = fold(request.query)
            filtered = [s for s in stations if sq in fold(s.get("name", ""))]
        else:
            filtered = list(stations)

        if not filtered:
            return ChatToolResponse(
                result=f"No stations in '{network_data.get('name')}' matched '{request.query}'."
            )

        # Distance sorting if GPS coordinates provided
        has_coords = request.latitude is not None and request.longitude is not None
        if has_coords:
            u_lat = request.latitude
            u_lon = request.longitude

            def get_dist(s: Dict[str, Any]) -> float:
                s_lat = s.get("latitude")
                s_lon = s.get("longitude")
                if s_lat is None or s_lon is None:
                    return 99999.0
                return haversine_distance(u_lat, u_lon, s_lat, s_lon)

            filtered = sorted(filtered, key=get_dist)

        limited = filtered[: request.limit]
        net_name = network_data.get("name", request.network_id)
        city = network_data.get("location", {}).get("city", "")

        lines = [f"### 🚲 Bike Stations: {net_name} ({city})\n"]
        for idx, s in enumerate(limited, 1):
            name = s.get("name", "Unknown Station")
            free_bikes = s.get("free_bikes", 0)
            empty_slots = s.get("empty_slots")
            slots_str = f", {empty_slots} empty docks" if empty_slots is not None else ""

            dist_str = ""
            if has_coords and s.get("latitude") is not None and s.get("longitude") is not None:
                dist_km = haversine_distance(request.latitude, request.longitude, s["latitude"], s["longitude"])
                if dist_km < 1.0:
                    dist_str = f" &middot; {int(dist_km * 1000)}m away"
                else:
                    dist_str = f" &middot; {dist_km:.1f}km away"

            lines.append(f"{idx}. **{name}**{dist_str}")
            lines.append(f"   - **{free_bikes} bikes available**{slots_str}")

        return ChatToolResponse(result="\n".join(lines))

    except KeyError:
        return ChatToolResponse(
            error=f"Bike network '{request.network_id}' not found. Use search_bike_networks to find valid network IDs."
        )
    except Exception:
        logger.exception("Unexpected error while retrieving bike stations")
        return ChatToolResponse(
            error="Unable to retrieve bike stations right now. Please try again later."
        )


@app.post("/tools/check_bike_station_status", response_model=ChatToolResponse)
async def check_bike_station_status(request: StationStatusRequest, raw_request: Request):
    """Check detailed live status of a specific station."""
    if not check_rate_limit(raw_request):
        return JSONResponse(
            status_code=429,
            content={"error": "Rate limit exceeded (max 60 requests/minute). Please slow down.", "result": None},
        )

    try:
        async with httpx.AsyncClient(timeout=API_TIMEOUT) as client:
            network_data = await fetch_network_details(client, request.network_id)

        stations = network_data.get("stations", [])
        needle = fold(request.station_id_or_name)

        matched_station = None
        # Exact ID match first
        for s in stations:
            if s.get("id") and fold(s.get("id")) == needle:
                matched_station = s
                break

        # Substring / name match fallback
        if matched_station is None:
            matched_station = find_by_name(stations, needle, lambda s: s.get("name", ""))

        if matched_station is None:
            return ChatToolResponse(
                error=f"No station matching '{request.station_id_or_name}' found in network '{request.network_id}'."
            )

        name = matched_station.get("name", "Unknown Station")
        free_bikes = matched_station.get("free_bikes", 0)
        empty_slots = matched_station.get("empty_slots")
        extra = matched_station.get("extra", {})

        ebikes = extra.get("ebikes")
        has_ebikes = ebikes is not None

        lines = [
            f"## 🚲 Station Status: {name}",
            f"**Network**: {network_data.get('name')} ({network_data.get('location', {}).get('city')})",
            f"- **Available Bikes**: {free_bikes}",
        ]
        if has_ebikes:
            lines.append(f"  *Includes E-Bikes*: {ebikes}")
        if empty_slots is not None:
            lines.append(f"- **Empty Return Docks**: {empty_slots}")

        total_docks = (free_bikes or 0) + (empty_slots or 0)
        if total_docks > 0:
            lines.append(f"- **Total Capacity**: {total_docks} docks")

        last_updated = matched_station.get("timestamp")
        if last_updated:
            lines.append(f"\n*Last updated*: {last_updated[:19].replace('T', ' ')} UTC")

        return ChatToolResponse(result="\n".join(lines))

    except KeyError:
        return ChatToolResponse(
            error=f"Bike network '{request.network_id}' not found."
        )
    except Exception:
        logger.exception("Unexpected error while checking bike station status")
        return ChatToolResponse(
            error="Unable to check bike station status right now. Please try again later."
        )


@app.post("/tools/get_city_bike_overview", response_model=ChatToolResponse)
async def get_city_bike_overview(request: CityOverviewRequest, raw_request: Request):
    """Get high-level citywide bike transit overview and fleet statistics."""
    if not check_rate_limit(raw_request):
        return JSONResponse(
            status_code=429,
            content={"error": "Rate limit exceeded (max 60 requests/minute). Please slow down.", "result": None},
        )

    target = fold(request.city_or_network)

    try:
        async with httpx.AsyncClient(timeout=API_TIMEOUT) as client:
            networks = await fetch_all_networks(client)

            # Match network ID first, then city name
            matched_net_id = None
            matched_net_name = None
            matched_city = None

            for n in networks:
                if fold(n.get("id", "")) == target:
                    matched_net_id = n.get("id")
                    matched_net_name = n.get("name")
                    matched_city = n.get("location", {}).get("city")
                    break

            if matched_net_id is None:
                n = find_by_name(networks, target, lambda n: n.get("location", {}).get("city", ""))
                if n:
                    matched_net_id = n.get("id")
                    matched_net_name = n.get("name")
                    matched_city = n.get("location", {}).get("city")

            if matched_net_id is None:
                return ChatToolResponse(
                    error=f"Could not find a bike-share system for '{request.city_or_network}'. Try searching with search_bike_networks."
                )

            network_data = await fetch_network_details(client, matched_net_id)

        stations = network_data.get("stations", [])
        total_stations = len(stations)
        total_bikes = sum(s.get("free_bikes", 0) for s in stations if s.get("free_bikes") is not None)
        total_empty = sum(s.get("empty_slots", 0) for s in stations if s.get("empty_slots") is not None)
        total_capacity = total_bikes + total_empty
        avail_pct = (total_bikes / total_capacity * 100) if total_capacity > 0 else 0

        # Top 3 stations by available bikes
        top_stations = sorted(stations, key=lambda s: s.get("free_bikes", 0), reverse=True)[:3]

        lines = [
            f"## 🚲 Micro-Mobility Overview: {matched_net_name} ({matched_city})",
            f"- **Active Stations**: {total_stations:,}",
            f"- **Available Bikes Fleet**: {total_bikes:,}",
            f"- **Empty Return Docks**: {total_empty:,}",
            f"- **Network Availability**: {avail_pct:.1f}% of docks holding bikes",
            "\n### Top Stations with High Availability:",
        ]
        for s in top_stations:
            lines.append(f"- **{s.get('name')}**: {s.get('free_bikes')} bikes available")

        return ChatToolResponse(result="\n".join(lines))

    except Exception:
        logger.exception("Unexpected error while generating city bike overview")
        return ChatToolResponse(
            error="Unable to generate a city bike overview right now. Please try again later."
        )
