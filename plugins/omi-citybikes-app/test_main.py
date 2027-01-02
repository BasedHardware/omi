"""Hermetic unit test suite for Omi CityBikes Global Micro-Mobility App.

All tests run in total network isolation using mocked CityBikes API fixtures.
"""

import importlib.util
import os
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

# Save original module entries to restore in tearDownModule
_original_sys_modules = {
    k: sys.modules[k] for k in ("models", "main") if k in sys.modules
}

# Ensure plugin directory is in sys.path and dynamically load modules
_plugin_dir = os.path.dirname(os.path.abspath(__file__))
if _plugin_dir not in sys.path:
    sys.path.insert(0, _plugin_dir)

# Load models module
models_path = os.path.join(_plugin_dir, "models.py")
spec_models = importlib.util.spec_from_file_location("models", models_path)
models_module = importlib.util.module_from_spec(spec_models)
sys.modules["models"] = models_module
spec_models.loader.exec_module(models_module)

# Load main module
main_path = os.path.join(_plugin_dir, "main.py")
spec_main = importlib.util.spec_from_file_location("main", main_path)
main_module = importlib.util.module_from_spec(spec_main)
sys.modules["main"] = main_module
spec_main.loader.exec_module(main_module)

app = main_module.app
clear_cache = main_module.clear_cache
clear_rate_limits = main_module.clear_rate_limits
haversine_distance = main_module.haversine_distance

# Try importing TestClient from starlette/fastapi
try:
    from starlette.testclient import TestClient
except ImportError:
    from fastapi.testclient import TestClient

# Realistic test fixtures
MOCK_NETWORKS_RESPONSE = {
    "networks": [
        {
            "id": "citi-bike-nyc",
            "name": "Citi Bike",
            "location": {
                "city": "New York, NY",
                "country": "US",
                "latitude": 40.7143528,
                "longitude": -74.0059731,
            },
        },
        {
            "id": "velib-metropole",
            "name": "Vélib' Métropole",
            "location": {
                "city": "Paris",
                "country": "FR",
                "latitude": 48.856614,
                "longitude": 2.3522219,
            },
        },
        {
            "id": "santander-cycles",
            "name": "Santander Cycles",
            "location": {
                "city": "London",
                "country": "GB",
                "latitude": 51.5073509,
                "longitude": -0.1277583,
            },
        },
        {
            "id": "bicing",
            "name": "Bicing",
            "location": {
                "city": "Barcelona",
                "country": "ES",
                "latitude": 41.3850639,
                "longitude": 2.1734035,
            },
        },
    ]
}

MOCK_NYC_DETAILS_RESPONSE = {
    "network": {
        "id": "citi-bike-nyc",
        "name": "Citi Bike",
        "location": {
            "city": "New York, NY",
            "country": "US",
            "latitude": 40.7143528,
            "longitude": -74.0059731,
        },
        "stations": [
            {
                "id": "station-broadway-1",
                "name": "Broadway & E 14th St",
                "latitude": 40.7345,
                "longitude": -73.9907,
                "free_bikes": 14,
                "empty_slots": 16,
                "timestamp": "2026-09-06T18:00:00Z",
                "extra": {"ebikes": 5, "has_ebikes": True},
            },
            {
                "id": "station-broadway-2",
                "name": "Broadway & W 42nd St",
                "latitude": 40.7558,
                "longitude": -73.9865,
                "free_bikes": 6,
                "empty_slots": 24,
                "timestamp": "2026-09-06T18:00:00Z",
                "extra": {"ebikes": 2, "has_ebikes": True},
            },
            {
                "id": "station-grand-central",
                "name": "Grand Central Terminal - 42nd St",
                "latitude": 40.7527,
                "longitude": -73.9772,
                "free_bikes": 22,
                "empty_slots": 8,
                "timestamp": "2026-09-06T18:00:00Z",
                "extra": {"ebikes": 8, "has_ebikes": True},
            },
        ],
    }
}


class MockResponse:
    """Mocked HTTP response object."""

    def __init__(self, status_code: int, json_data: dict):
        self.status_code = status_code
        self._json_data = json_data

    def json(self):
        return self._json_data


class TestCityBikesApp(unittest.TestCase):
    """Hermetic unit tests for CityBikes plugin endpoints."""

    def setUp(self):
        clear_cache()
        clear_rate_limits()
        self.client = TestClient(app)

    def tearDown(self):
        clear_cache()
        clear_rate_limits()

    # --- System & Metadata Tests ---

    def test_root_endpoint(self):
        """GET / returns HTML landing page."""
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp.headers["content-type"])
        self.assertIn("Omi CityBikes Integration App", resp.text)

    def test_health_endpoint(self):
        """GET /health returns 200 with service status."""
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["service"], "omi-citybikes-app")

    def test_manifest_endpoint(self):
        """GET /.well-known/omi-tools.json returns valid discovery manifest."""
        resp = self.client.get("/.well-known/omi-tools.json")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["schema_version"], "v1")
        self.assertIn("tools", data)
        self.assertEqual(len(data["tools"]), 4)

        tool_names = [t["name"] for t in data["tools"]]
        self.assertIn("search_bike_networks", tool_names)
        self.assertIn("get_nearby_bike_stations", tool_names)
        self.assertIn("check_bike_station_status", tool_names)
        self.assertIn("get_city_bike_overview", tool_names)

    # --- Math & Distance Helper Tests ---

    def test_haversine_distance_calculation(self):
        """Verify Haversine formula calculation between known geographic coordinates."""
        # Distance between Paris (48.8566, 2.3522) and London (51.5074, -0.1278) ~ 343 km
        dist = haversine_distance(48.8566, 2.3522, 51.5074, -0.1278)
        self.assertAlmostEqual(dist, 343.5, delta=5.0)

        # Distance to same point should be 0.0
        dist_zero = haversine_distance(40.7128, -74.0060, 40.7128, -74.0060)
        self.assertAlmostEqual(dist_zero, 0.0, places=4)

    # --- Tool 1: search_bike_networks ---

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_search_bike_networks_by_city(self, mock_get):
        """Search networks matching city name."""
        mock_get.return_value = MockResponse(200, MOCK_NETWORKS_RESPONSE)

        payload = {"query": "Paris", "limit": 5}
        resp = self.client.post("/tools/search_bike_networks", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        self.assertIn("Vélib' Métropole", data["result"])
        self.assertIn("velib-metropole", data["result"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_search_bike_networks_by_brand(self, mock_get):
        """Search networks matching brand name or network ID."""
        mock_get.return_value = MockResponse(200, MOCK_NETWORKS_RESPONSE)

        payload = {"query": "Citi Bike", "limit": 5}
        resp = self.client.post("/tools/search_bike_networks", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        self.assertIn("Citi Bike", data["result"])
        self.assertIn("citi-bike-nyc", data["result"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_names_match_with_or_without_accents(self, mock_get):
        """Montreal finds Montréal, and Montréal still does."""
        cities = {"bixi": "Montréal, QC", "publibike": "Zürich", "bysykkelen": "Tromsø", "rower": "Łódź"}
        networks = {
            "networks": [
                {"id": net, "name": "City Bikes", "location": {"city": city, "country": "XX"}}
                for net, city in cities.items()
            ]
        }
        details = {
            "network": {
                "id": "bixi",
                "name": "BIXI",
                "location": {"city": "Montréal, QC", "country": "CA"},
                "stations": [
                    {"id": "s1", "name": "Métro Mont-Royal", "free_bikes": 4, "empty_slots": 3},
                    {"id": "s2", "name": "Parc Jarry", "free_bikes": 1, "empty_slots": 9},
                ],
            }
        }

        async def answer(url, **kwargs):
            return MockResponse(200, networks if url.endswith("/networks") else details)

        mock_get.side_effect = answer
        for query, city in (
            ("quebec", None),
            ("montreal", "Montréal"),
            ("Montréal", "Montréal"),
            ("Zurich", "Zürich"),
            ("Tromso", "Tromsø"),
            ("lodz", "Łódź"),
        ):
            with self.subTest(query=query):
                found = self.client.post("/tools/search_bike_networks", json={"query": query}).json()
                self.assertIn(city or "No bike-share networks found", found["result"])
        overview = self.client.post("/tools/get_city_bike_overview", json={"city_or_network": "Montreal"}).json()
        self.assertIsNone(overview["error"])
        station = {"network_id": "bixi", "station_id_or_name": "metro mont-royal"}
        self.assertIn(
            "Métro Mont-Royal", self.client.post("/tools/check_bike_station_status", json=station).json()["result"]
        )
        nearby = {"network_id": "bixi", "query": "metro"}
        result = self.client.post("/tools/get_nearby_bike_stations", json=nearby).json()["result"]
        self.assertIn("Métro Mont-Royal", result)
        self.assertNotIn("Parc Jarry", result)

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_an_exact_name_wins_over_an_earlier_partial_one(self, mock_get):
        """Laško is not Łaskowa, and the station Chateau is not Argenson - Château."""
        networks = {
            "networks": [
                {"id": net, "name": net, "location": {"city": city, "country": "XX"}}
                for net, city in (
                    ("metrorower", "Łaskowa"),
                    ("micikel", "Laško"),
                    ("kolumbus", "Lillestrøm"),
                    ("vlille", "Lille, FR"),
                    ("metro", "Valencia, Metropolitana"),
                    ("valenbisi", "Valencia"),
                )
            ]
        }
        stations = [
            {"id": "s0", "name": None, "free_bikes": 0, "empty_slots": 9},
            {"id": "s1", "name": "Argenson - Château", "free_bikes": 0, "empty_slots": 9},
            {"id": "s2", "name": "Chateau", "free_bikes": 12, "empty_slots": 3},
        ]

        async def answer(url, **kwargs):
            if url.endswith("/networks"):
                return MockResponse(200, networks)
            net = url.rsplit("/", 1)[1]
            return MockResponse(200, {"network": {"id": net, "name": net, "location": {}, "stations": stations}})

        mock_get.side_effect = answer
        for city, net in (
            ("Laško", "micikel"),
            ("lasko", "micikel"),
            ("Lille", "vlille"),
            ("lillestrom", "kolumbus"),
            ("Valencia", "valenbisi"),
        ):
            with self.subTest(city=city):
                overview = self.client.post("/tools/get_city_bike_overview", json={"city_or_network": city}).json()
                self.assertIn(net, overview["result"])
        station = {"network_id": "velib", "station_id_or_name": "chateau"}
        status = self.client.post("/tools/check_bike_station_status", json=station).json()["result"]
        self.assertIn("12", status)
        self.assertNotIn("Argenson", status)

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_search_bike_networks_no_match(self, mock_get):
        """Search returns helpful message when no networks match query."""
        mock_get.return_value = MockResponse(200, MOCK_NETWORKS_RESPONSE)

        payload = {"query": "NonexistentCityXYZ", "limit": 5}
        resp = self.client.post("/tools/search_bike_networks", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        self.assertIn("No bike-share networks found", data["result"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_search_bike_networks_upstream_error(self, mock_get):
        """Handle upstream HTTP failure gracefully."""
        mock_get.return_value = MockResponse(500, {})

        payload = {"query": "New York"}
        resp = self.client.post("/tools/search_bike_networks", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNotNone(data["error"])
        self.assertIn("Failed to search bike networks", data["error"])

    # --- Tool 2: get_nearby_bike_stations ---

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_get_nearby_bike_stations_query_filter(self, mock_get):
        """Filter stations within a network by street name query."""
        mock_get.return_value = MockResponse(200, MOCK_NYC_DETAILS_RESPONSE)

        payload = {"network_id": "citi-bike-nyc", "query": "Broadway"}
        resp = self.client.post("/tools/get_nearby_bike_stations", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        self.assertIn("Broadway & E 14th St", data["result"])
        self.assertIn("Broadway & W 42nd St", data["result"])
        self.assertNotIn("Grand Central", data["result"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_get_nearby_bike_stations_distance_sort(self, mock_get):
        """Sort stations by GPS proximity when coordinates are provided."""
        mock_get.return_value = MockResponse(200, MOCK_NYC_DETAILS_RESPONSE)

        # Near Grand Central (40.7527, -73.9772)
        payload = {
            "network_id": "citi-bike-nyc",
            "latitude": 40.7527,
            "longitude": -73.9772,
            "limit": 3,
        }
        resp = self.client.post("/tools/get_nearby_bike_stations", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        # Grand Central should be first because distance is 0m away
        lines = data["result"].split("\n")
        first_station_line = [l for l in lines if l.startswith("1. ")][0]
        self.assertIn("Grand Central", first_station_line)
        self.assertIn("0m away", first_station_line)

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_get_nearby_bike_stations_network_not_found(self, mock_get):
        """Return clear error when network_id does not exist."""
        mock_get.return_value = MockResponse(404, {})

        payload = {"network_id": "unknown-network-xyz"}
        resp = self.client.post("/tools/get_nearby_bike_stations", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNotNone(data["error"])
        self.assertIn("not found", data["error"])

    # --- Tool 3: check_bike_station_status ---

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_check_bike_station_status_by_name(self, mock_get):
        """Find station by name and return live counts."""
        mock_get.return_value = MockResponse(200, MOCK_NYC_DETAILS_RESPONSE)

        payload = {
            "network_id": "citi-bike-nyc",
            "station_id_or_name": "Grand Central",
        }
        resp = self.client.post("/tools/check_bike_station_status", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        self.assertIn("Grand Central Terminal - 42nd St", data["result"])
        self.assertIn("**Available Bikes**: 22", data["result"])
        self.assertIn("*Includes E-Bikes*: 8", data["result"])
        self.assertIn("**Empty Return Docks**: 8", data["result"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_check_bike_station_status_by_id(self, mock_get):
        """Find station by exact ID."""
        mock_get.return_value = MockResponse(200, MOCK_NYC_DETAILS_RESPONSE)

        payload = {
            "network_id": "citi-bike-nyc",
            "station_id_or_name": "station-broadway-1",
        }
        resp = self.client.post("/tools/check_bike_station_status", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        self.assertIn("Broadway & E 14th St", data["result"])
        self.assertIn("**Available Bikes**: 14", data["result"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_check_bike_station_status_not_found(self, mock_get):
        """Return error if station does not exist in network."""
        mock_get.return_value = MockResponse(200, MOCK_NYC_DETAILS_RESPONSE)

        payload = {
            "network_id": "citi-bike-nyc",
            "station_id_or_name": "Nonexistent Station 999",
        }
        resp = self.client.post("/tools/check_bike_station_status", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNotNone(data["error"])
        self.assertIn("No station matching", data["error"])

    # --- Tool 4: get_city_bike_overview ---

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_get_city_bike_overview_by_city(self, mock_get):
        """Generate citywide statistics by city name."""
        mock_get.side_effect = [
            MockResponse(200, MOCK_NETWORKS_RESPONSE),
            MockResponse(200, MOCK_NYC_DETAILS_RESPONSE),
        ]

        payload = {"city_or_network": "New York"}
        resp = self.client.post("/tools/get_city_bike_overview", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        self.assertIn("Micro-Mobility Overview: Citi Bike", data["result"])
        self.assertIn("**Active Stations**: 3", data["result"])
        # Total bikes = 14 + 6 + 22 = 42
        self.assertIn("**Available Bikes Fleet**: 42", data["result"])
        # Total empty = 16 + 24 + 8 = 48
        self.assertIn("**Empty Return Docks**: 48", data["result"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_get_city_bike_overview_unknown(self, mock_get):
        """Return error when city or network cannot be located."""
        mock_get.return_value = MockResponse(200, MOCK_NETWORKS_RESPONSE)

        payload = {"city_or_network": "AtlantisCity"}
        resp = self.client.post("/tools/get_city_bike_overview", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNotNone(data["error"])
        self.assertIn("Could not find a bike-share system", data["error"])

    # --- Validation & Caching & Rate Limiting ---

    def test_request_validation_error(self):
        """Empty query triggers 422 with structured ChatToolResponse error."""
        resp = self.client.post("/tools/search_bike_networks", json={"query": "   "})
        self.assertEqual(resp.status_code, 422)
        data = resp.json()
        self.assertIsNotNone(data["error"])
        self.assertIn("Validation error", data["error"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_caching_behavior(self, mock_get):
        """Verify network list is cached and doesn't hit upstream on consecutive calls."""
        mock_get.return_value = MockResponse(200, MOCK_NETWORKS_RESPONSE)

        # First call
        resp1 = self.client.post("/tools/search_bike_networks", json={"query": "Paris"})
        self.assertEqual(resp1.status_code, 200)

        # Second call
        resp2 = self.client.post("/tools/search_bike_networks", json={"query": "London"})
        self.assertEqual(resp2.status_code, 200)

        # mock_get should only be called once due to in-memory TTL caching
        self.assertEqual(mock_get.call_count, 1)

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_rate_limiting(self, mock_get):
        """Verify 61st request in the window triggers HTTP 429."""
        mock_get.return_value = MockResponse(200, MOCK_NETWORKS_RESPONSE)

        # Exhaust 60 allowed requests
        for _ in range(60):
            r = self.client.post("/tools/search_bike_networks", json={"query": "Paris"})
            self.assertEqual(r.status_code, 200)

        # 61st request should be blocked by rate limiter
        blocked = self.client.post("/tools/search_bike_networks", json={"query": "Paris"})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Rate limit exceeded", blocked.json()["error"])

    def test_nearby_stations_single_coordinate_rejected(self):
        """Supplying only latitude or only longitude triggers a 422 validation error."""
        payload_lat_only = {
            "network_id": "citi-bike-nyc",
            "latitude": 40.7128,
        }
        resp = self.client.post("/tools/get_nearby_bike_stations", json=payload_lat_only)
        self.assertEqual(resp.status_code, 422)
        self.assertIn("Both latitude and longitude must be provided together", resp.json()["error"])

        payload_lon_only = {
            "network_id": "citi-bike-nyc",
            "longitude": -74.0060,
        }
        resp = self.client.post("/tools/get_nearby_bike_stations", json=payload_lon_only)
        self.assertEqual(resp.status_code, 422)
        self.assertIn("Both latitude and longitude must be provided together", resp.json()["error"])

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_station_status_mixed_case_network_id_normalized(self, mock_get):
        """Mixed-case network IDs in StationStatusRequest are normalized to lowercase."""
        mock_get.return_value = MockResponse(200, MOCK_NYC_DETAILS_RESPONSE)

        payload = {
            "network_id": "Citi-Bike-NYC",
            "station_id_or_name": "station-broadway-1",
        }
        resp = self.client.post("/tools/check_bike_station_status", json=payload)
        self.assertEqual(resp.status_code, 200)
        # Verify the upstream network endpoint was called with lowercased id
        mock_get.assert_called_once()
        called_url = mock_get.call_args[0][0]
        self.assertIn("/networks/citi-bike-nyc", called_url)

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_rate_limiter_spoofed_forwarded_header_ignored(self, mock_get):
        """X-Forwarded-For headers from untrusted direct peer IP are ignored for rate limiting."""
        mock_get.return_value = MockResponse(200, MOCK_NETWORKS_RESPONSE)

        # Exhaust 60 requests from untrusted peer (testclient is not in TRUSTED_PROXIES)
        for i in range(60):
            r = self.client.post("/tools/search_bike_networks", json={"query": "Paris"}, headers={"X-Forwarded-For": f"1.2.3.{i}"})
            self.assertEqual(r.status_code, 200)

        # 61st request should be blocked despite having a new spoofed X-Forwarded-For IP
        blocked = self.client.post("/tools/search_bike_networks", json={"query": "Paris"}, headers={"X-Forwarded-For": "9.9.9.9"})
        self.assertEqual(blocked.status_code, 429)

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_rate_limiter_trusted_proxy_honors_forwarded_header(self, mock_get):
        """When direct peer is in TRUSTED_PROXIES, X-Forwarded-For is trusted."""
        mock_get.return_value = MockResponse(200, MOCK_NETWORKS_RESPONSE)

        with patch.object(main_module, "TRUSTED_PROXIES", {"testclient"}):
            # 60 requests from 60 different client IPs forwarded by trusted proxy should all succeed
            for i in range(60):
                r = self.client.post("/tools/search_bike_networks", json={"query": "Paris"}, headers={"X-Forwarded-For": f"10.0.0.{i}"})
                self.assertEqual(r.status_code, 200)

            # 61st request from a new client IP via trusted proxy also succeeds without being throttled
            r_new = self.client.post("/tools/search_bike_networks", json={"query": "Paris"}, headers={"X-Forwarded-For": "10.0.0.99"})
            self.assertEqual(r_new.status_code, 200)

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_station_cache_lru_order_refreshed_on_hit(self, mock_get):
        """Cache hits refresh access order in OrderedDict to ensure true LRU eviction."""
        net1_resp = {"network": {"id": "net-1", "name": "Net 1", "stations": []}}
        net2_resp = {"network": {"id": "net-2", "name": "Net 2", "stations": []}}
        mock_get.side_effect = [
            MockResponse(200, net1_resp),
            MockResponse(200, net2_resp),
        ]

        # Fetch net-1 then net-2
        self.client.post("/tools/get_nearby_bike_stations", json={"network_id": "net-1"})
        self.client.post("/tools/get_nearby_bike_stations", json={"network_id": "net-2"})

        # Access net-1 again (cache hit) -> should move net-1 to end (most recently used)
        self.client.post("/tools/get_nearby_bike_stations", json={"network_id": "net-1"})

        # Verify net-1 is now at the end of OrderedDict keys
        cache_keys = list(main_module._stations_cache.keys())
        self.assertEqual(cache_keys[-1], "net-1")

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_station_list_mutation_prevented(self, mock_get):
        """Sorting stations by GPS distance does not mutate the order of stations in cached data."""
        mock_get.return_value = MockResponse(200, MOCK_NYC_DETAILS_RESPONSE)

        # Distance query near Grand Central (station-grand-central is index 2 in original fixture)
        payload = {
            "network_id": "citi-bike-nyc",
            "latitude": 40.7527,
            "longitude": -73.9772,
            "limit": 3,
        }
        resp = self.client.post("/tools/get_nearby_bike_stations", json=payload)
        self.assertEqual(resp.status_code, 200)

        # Verify underlying cached stations list retains its original pristine ordering
        cached_network = main_module._stations_cache["citi-bike-nyc"][1]
        first_cached_station = cached_network["stations"][0]["id"]
        self.assertEqual(first_cached_station, "station-broadway-1")

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    def test_zero_coordinate_handled_properly(self, mock_get):
        """Stations with latitude=0.0 or longitude=0.0 are valid and receive distance formatting."""
        zero_station_response = {
            "network": {
                "id": "null-island-bike",
                "name": "Null Island Bikes",
                "location": {"city": "Gulf of Guinea", "country": "GH"},
                "stations": [
                    {
                        "id": "station-zero",
                        "name": "Null Island Buoy Station",
                        "latitude": 0.0,
                        "longitude": 0.0,
                        "free_bikes": 5,
                        "empty_slots": 5,
                    }
                ],
            }
        }
        mock_get.return_value = MockResponse(200, zero_station_response)

        payload = {
            "network_id": "null-island-bike",
            "latitude": 0.001,
            "longitude": 0.001,
        }
        resp = self.client.post("/tools/get_nearby_bike_stations", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNone(data["error"])
        self.assertIn("Null Island Buoy Station", data["result"])
        # Should contain distance string (e.g. 157m away)
        self.assertIn("away", data["result"])


def tearDownModule():
    """Restore global sys.modules state to prevent cross-test pollution."""
    for mod_name in ("models", "main"):
        if mod_name in _original_sys_modules:
            sys.modules[mod_name] = _original_sys_modules[mod_name]
        elif mod_name in sys.modules:
            del sys.modules[mod_name]


if __name__ == "__main__":
    unittest.main()
