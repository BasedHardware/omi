"""Account binding for standalone plugins: backend-signed calls, settings session, OAuth state.

Covers the shared ``omi_plugin_auth.py`` (one identical copy per app directory)
against the real backend signer in ``backend/utils/plugin_transport.py``, then
drives every bound app's real FastAPI routes:

* ``/tools/*`` and backend webhooks reject unsigned or mismatched calls and
  accept a call the backend signed for the same account, path, method and body.
* settings writes and disconnect reject a request without the signed-in session.
* settings pages and OAuth start need a fresh ``omi_token`` or the session.
* setup-status routes answer only a ``status`` grant or the session for the account.
* OAuth callbacks take the account from the browser-bound state, never the query.

Third-party provider libraries and each app's storage module are stubbed; FastAPI,
Starlette and pydantic are real. Run: bash scripts/run-plugin-account-binding-tests.sh
"""

import asyncio
import hashlib
import importlib
import importlib.util
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
import types
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest import mock

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

PLUGINS = Path(__file__).resolve().parent
REPO = PLUGINS.parent
REFERENCE = PLUGINS / "omi-twitter-chat-tools-app" / "omi_plugin_auth.py"
APP_ID = "synthetic-plugin-app"
BASE = "https://plugin.example.invalid"
UID = "user-a"
OTHER = "user-b"

BOUND_APPS = {
    "omi-twitter-chat-tools-app",
    "omi-slack-app",
    "omi-google-calendar-app",
    "omi-notion-app",
    "omi-dropbox-app",
    "omi-linear-app",
    "omi-whoop-app",
    "omi-hive-app",
    "omi-clickup-app",
    "omi-github-app",
}
# Bound apps whose /tools/* routes still use their own shared-secret guard.
LEGACY_TOOL_AUTH = {"omi-github-app"}


def _load_by_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(REPO))
from backend.testing.plugin_transport_test_keys import K1, K2, config_for, encoded, keyring
from backend.utils.plugin_transport import PluginTransport
from plugin_transport_wire import DELIVERY_HEADER, ISSUER, canonical_payload, query_digest

SIGNER = PluginTransport(APP_ID, BASE)
auth = _load_by_path("omi_plugin_auth_under_test", REFERENCE)


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    for name, value in config_for().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("OMI_PLUGIN_APP_ID", APP_ID)
    monkeypatch.setenv("OMI_PLUGIN_COOKIE_SECRET", encoded(b"c" * 32))
    monkeypatch.setenv("OMI_PLUGIN_REPLAY_DB_PATH", str(tmp_path / "replay.sqlite"))
    monkeypatch.delenv("OMI_PLUGIN_REPLAY_REDIS_URL", raising=False)


def _launch_token(path, uid=UID, scope="setup"):
    url = SIGNER.setup_url(BASE + path, uid, scope)
    return parse_qs(urlsplit(url).query)["omi_token"][0]


def _signed(path: str, body, uid: str = UID, method: str = "POST", query: str = "") -> dict:
    url = BASE + path + (f"?{query}" if query else "")
    return SIGNER.delivery_headers(uid, url, body, method)


def _post_json(client: TestClient, path: str, body, headers=None, params=None):
    # The backend sends httpx's JSON encoding, not the canonical form it signs.
    return client.post(
        path,
        content=json.dumps(body, ensure_ascii=False),
        headers={"Content-Type": "application/json", **(headers or {})},
        params=params,
    )


# ---------------------------------------------------------------------------
# The shared module
# ---------------------------------------------------------------------------


def test_every_bound_app_carries_an_identical_copy():
    copies = {path.parent.name: path.read_bytes() for path in PLUGINS.glob("*/omi_plugin_auth.py")}
    assert set(copies) == BOUND_APPS
    reference = REFERENCE.read_bytes()
    assert {name for name, content in copies.items() if content != reference} == set()
    wire = (REPO / "backend/utils/plugin_transport_wire.py").read_bytes()
    roots = [PLUGINS, PLUGINS / "omi-pcloud-app", *(PLUGINS / app for app in BOUND_APPS)]
    assert all((root / "plugin_transport_wire.py").read_bytes() == wire for root in roots)


def _module_app(verifier=auth) -> FastAPI:
    app = FastAPI()

    @app.get("/tools/{name}")
    async def read_tool(arguments: dict = Depends(verifier.require_tool_call)):
        return arguments

    @app.get("/settings")
    def settings(request: Request, uid: str, omi_token: str | None = None):
        if verifier.page_account(request, uid, omi_token) is None:
            raise verifier.HTTPException(401)
        from fastapi.responses import JSONResponse

        return verifier.start_session(JSONResponse({"uid": uid}), uid)

    @app.post("/tools/act", dependencies=[Depends(verifier.require_tool_call)])
    async def act(request: Request):
        return {"uid": (await request.json())["uid"]}

    @app.post("/webhook", dependencies=[Depends(verifier.require_query_delivery)])
    async def webhook(uid: str):
        return {"uid": uid}

    @app.post("/audio", dependencies=[Depends(verifier.require_query_raw_delivery)])
    async def audio(uid: str):
        return {"uid": uid}

    return app


MODULE_CLIENT = TestClient(_module_app())
BODY = {"uid": UID, "text": "héllo", "geolocation": {"lat": 1.5}}


def test_signed_tool_call_is_accepted():
    response = _post_json(MODULE_CLIENT, "/tools/act", BODY, _signed("/tools/act", BODY))
    assert response.status_code == 200 and response.json() == {"uid": UID}


def test_unsigned_or_mismatched_tool_calls_are_rejected():
    for headers, body in [
        ({}, BODY),
        (_signed("/tools/act", BODY, uid=OTHER), BODY),
        (_signed("/tools/act", {**BODY, "uid": OTHER}, uid=OTHER), BODY),
        (_signed("/tools/act", BODY), {**BODY, "text": "changed"}),
        (_signed("/tools/act", {**BODY, "uid": OTHER}), {**BODY, "uid": OTHER}),
        (_signed("/tools/other", BODY), BODY),
        (_signed("/tools/act", BODY, method="PUT"), BODY),
        ({DELIVERY_HEADER: "not-a-token"}, BODY),
    ]:
        assert _post_json(MODULE_CLIENT, "/tools/act", body, headers).status_code == 401


def _forge(claims: dict, *, key=K1, alg: str = "EdDSA", headers=None) -> str:
    import jwt

    return jwt.encode(claims, key, algorithm=alg, headers=headers if headers is not None else {"kid": "k1"})


def _delivery_claims(**overrides) -> dict:
    now = int(time.time())
    return {
        "iss": ISSUER,
        "aud": APP_ID,
        "sub": UID,
        "scope": "delivery",
        "iat": now,
        "exp": now + 60,
        "jti": "synthetic-unique-id",
        "path": "/tools/act",
        "method": "POST",
        "sha256": hashlib.sha256(canonical_payload(BODY)).hexdigest(),
        "query_sha256": query_digest([]),
        "idempotency_key": None,
        **overrides,
    }


@pytest.mark.parametrize(
    "claims, signing",
    [
        ({"iat": 5, "exp": 65}, {}),
        ({"aud": "another-app"}, {}),
        ({"aud": [APP_ID]}, {}),
        ({"iss": "someone-else"}, {}),
        ({"scope": "setup"}, {}),
        ({"sub": ""}, {}),
        ({"iat": True}, {}),
        ({"exp": "later"}, {}),
        ({}, {"key": K2}),
        ({}, {"key": None, "alg": "none"}),
        ({}, {"key": b"s" * 32, "alg": "HS256"}),
        ({}, {"headers": {}}),
        ({}, {"headers": {"kid": "unregistered"}}),
        ({}, {"headers": {"kid": "k1", "typ": "different"}}),
    ],
)
def test_forged_expired_or_misdirected_tokens_are_rejected(claims, signing):
    token = _forge(_delivery_claims(**claims), **signing)
    response = _post_json(MODULE_CLIENT, "/tools/act", BODY, {DELIVERY_HEADER: token})
    assert response.status_code == 401


@pytest.mark.parametrize("iat_offset, exp_offset", [(0, 61), (16, 60), (-75, -16)])
def test_delivery_ttl_and_clock_skew_are_bounded(iat_offset, exp_offset):
    now = int(time.time())
    token = _forge(_delivery_claims(iat=now + iat_offset, exp=now + exp_offset))
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY, {DELIVERY_HEADER: token}).status_code == 401


def test_unconfigured_plugin_fails_closed(monkeypatch):
    headers = _signed("/tools/act", BODY)
    monkeypatch.delenv("OMI_PLUGIN_VERIFY_KEYS")
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY).status_code == 503
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY, headers).status_code == 503
    monkeypatch.setenv("OMI_PLUGIN_VERIFY_KEYS", "malformed")
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY, headers).status_code == 503


def test_no_environment_setting_accepts_an_unsigned_call(monkeypatch):
    # A former rollout setting must stay inert: unsigned or mis-bound calls fail closed.
    for mode in ("transition", "enforce", "off"):
        monkeypatch.setenv("OMI_PLUGIN_AUTH_MODE", mode)
        assert _post_json(MODULE_CLIENT, "/tools/act", BODY).status_code == 401
        assert _post_json(MODULE_CLIENT, "/tools/act", BODY, _signed("/tools/act", BODY, uid=OTHER)).status_code == 401
    assert not hasattr(auth, "_transition_mode")


def test_query_account_webhook_binds_the_query_uid():
    body = {"session_id": UID, "segments": [{"text": "hi", "start": 0.25}]}
    headers = _signed("/webhook", body, query=f"uid={UID}")
    assert _post_json(MODULE_CLIENT, "/webhook", body, headers, {"uid": UID}).status_code == 200
    assert _post_json(MODULE_CLIENT, "/webhook", body, headers, {"uid": OTHER}).status_code == 401
    assert _post_json(MODULE_CLIENT, "/webhook", body, None, {"uid": UID}).status_code == 401


def test_raw_audio_webhook_binds_the_exact_bytes_and_sample_rate():
    data = b"\x00\x01\x02audio"
    url = f"/audio?uid={UID}&sample_rate=16000"
    headers = SIGNER.raw_delivery_headers(UID, BASE + url, data)
    assert MODULE_CLIENT.post(url.replace("16000", "32000"), content=data, headers=headers).status_code == 401
    assert MODULE_CLIENT.post(url, content=data + b"x", headers=headers).status_code == 401
    assert MODULE_CLIENT.post(url + f"&uid={UID}", content=data, headers=headers).status_code == 401
    assert MODULE_CLIENT.post(url, content=data, headers=headers).status_code == 200
    assert MODULE_CLIENT.post(url, content=data, headers=headers).status_code == 401


def test_get_tool_binds_encoded_path_ordered_query_and_empty_body():
    url = f"/tools/%61ct?tag=first&tag=&tag=last&uid={UID}&text=h%C3%A9llo"
    headers = SIGNER.delivery_headers(UID, BASE + url, None, "GET")
    assert MODULE_CLIENT.get(url.replace("%61ct", "act"), headers=headers).status_code == 401
    assert MODULE_CLIENT.get(url.replace("first&tag=&tag=last", "last&tag=&tag=first"), headers=headers).status_code == 401
    assert MODULE_CLIENT.request("GET", url, headers=headers, content=b"{}").status_code == 401
    response = MODULE_CLIENT.get(url, headers=headers)
    assert response.status_code == 200 and response.json()["text"] == "héllo"


def test_bound_idempotency_and_single_signature_header():
    url = BASE + "/tools/act"
    headers = SIGNER.delivery_headers(UID, url, BODY, idempotency_key="one")
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY, headers).status_code == 401
    signature = headers[DELIVERY_HEADER]
    duplicate = MODULE_CLIENT.post(
        "/tools/act", json=BODY,
        headers=[(DELIVERY_HEADER, signature), (DELIVERY_HEADER, signature), ("X-Omi-Idempotency-Key", "one")],
    )
    assert duplicate.status_code == 401
    duplicate_key = MODULE_CLIENT.post(
        "/tools/act", json=BODY,
        headers=[(DELIVERY_HEADER, signature), ("X-Omi-Idempotency-Key", "one"), ("X-Omi-Idempotency-Key", "one")],
    )
    assert duplicate_key.status_code == 401
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY, {**headers, "X-Omi-Idempotency-Key": "one"}).status_code == 200


def test_shared_replay_store_survives_verifier_restart_and_fails_closed(monkeypatch, tmp_path):
    other = _load_by_path("second_verifier", REFERENCE)
    headers = _signed("/tools/act", BODY)
    launch = SIGNER.setup_url(BASE + "/settings?theme=", UID)
    with TestClient(_module_app(auth), base_url=BASE) as first, TestClient(_module_app(other), base_url=BASE) as second:
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(_post_json, client, "/tools/act", BODY, headers) for client in (first, second)]
            assert sorted(attempt.result().status_code for attempt in attempts) == [200, 401]
        assert first.get(launch).status_code == 200
        assert first.get(launch).status_code == 200
        assert second.get(launch).status_code == 401

    restarted = _load_by_path("restarted_verifier", REFERENCE)
    with TestClient(_module_app(restarted), base_url=BASE) as client:
        assert _post_json(client, "/tools/act", BODY, headers).status_code == 401
        assert client.get(launch).status_code == 401
        monkeypatch.setenv("OMI_PLUGIN_REPLAY_DB_PATH", str(tmp_path / "missing" / "nonce.sqlite"))
        assert _post_json(client, "/tools/act", BODY, _signed("/tools/act", BODY)).status_code == 503
        assert client.get(SIGNER.setup_url(BASE + "/settings", UID)).status_code == 503


class _Req:
    def __init__(self, cookies=None, *, path="/settings", query=()):
        self.cookies = cookies or {}
        self.scope = {"raw_path": path.encode(), "query_string": urlencode(query).encode()}


class _Resp:
    def __init__(self):
        self.cookies = {}

    def set_cookie(self, name, value, **kwargs):
        assert kwargs["httponly"] and kwargs["secure"] and kwargs["samesite"] == "lax"
        self.cookies[name] = value

    def delete_cookie(self, name, **kwargs):
        self.cookies.pop(name, None)


def test_settings_page_needs_a_fresh_grant_or_the_session(monkeypatch):
    grant = _launch_token("/settings")
    request = _Req(query=[("uid", UID), ("omi_token", grant)])
    assert auth.page_account(_Req(), UID, None) is None
    assert auth.page_account(request, OTHER, grant) is None
    assert auth.page_account(_Req(path="/other", query=[("uid", UID), ("omi_token", grant)]), UID, grant) is None
    assert auth.page_account(request, UID, grant) == UID
    assert auth.page_account(request, UID, grant) is None

    response = auth.start_session(_Resp(), UID)
    session = {auth.SESSION_COOKIE: response.cookies[auth.SESSION_COOKIE]}
    monkeypatch.setenv("OMI_PLUGIN_VERIFY_KEYS", keyring(k2=K2))
    assert auth.page_account(_Req(session), UID, None) == UID
    assert auth.page_account(_Req(session), OTHER, None) is None


def test_session_is_required_for_the_same_account():
    session = {auth.SESSION_COOKIE: auth.start_session(_Resp(), UID).cookies[auth.SESSION_COOKIE]}
    assert auth.require_session(_Req(session), UID) == UID
    for request, uid in [
        (_Req(), UID),
        (_Req(session), OTHER),
        (_Req({auth.SESSION_COOKIE: session[auth.SESSION_COOKIE] + "0"}), UID),
        (_Req({auth.SESSION_COOKIE: f"{encoded(OTHER.encode())}.9999999999.00"}), OTHER),
        (_Req({auth.SESSION_COOKIE: "x.٣.y"}), UID),
    ]:
        with pytest.raises(auth.HTTPException) as raised:
            auth.require_session(request, uid)
        assert raised.value.status_code == 401
    with mock.patch.object(auth.time, "time", return_value=time.time() + auth.SESSION_TTL_SECONDS + 1):
        with pytest.raises(auth.HTTPException):
            auth.require_session(_Req(session), UID)


def test_setup_status_needs_a_status_grant_or_the_session():
    grant = _launch_token("/status", scope="status")
    params = [("uid", UID), ("omi_token", grant)]
    status = _Req(path="/status", query=params)
    assert auth.require_status(status, UID) == UID
    assert auth.require_status(_Req(path="/status", query=list(reversed(params))), UID) == UID

    session = {auth.SESSION_COOKIE: auth.start_session(_Resp(), UID).cookies[auth.SESSION_COOKIE]}
    assert auth.require_status(_Req(session), UID) == UID
    for request, uid in [
        (_Req(), UID),
        (status, OTHER),
        (status, None),
        (_Req(path="/other", query=params), UID),
        (_Req(path="/status", query=[("uid", UID), ("omi_token", _launch_token("/status"))]), UID),
        (_Req(path="/status", query=[*params, ("omi_token", grant)]), UID),
        (_Req(path="/status", query=[*params, ("uid", UID)]), UID),
        (_Req(path="/status", query=[*params, ("theme", "")]), UID),
        (_Req(session), OTHER),
    ]:
        with pytest.raises(auth.HTTPException) as raised:
            auth.require_status(request, uid)
        assert raised.value.status_code == 401


def test_oauth_state_is_random_and_bound_to_the_starting_browser():
    first, second = _Resp(), _Resp()
    state = auth.start_oauth(first, UID)
    other_state = auth.start_oauth(second, UID)
    assert state != other_state and UID not in state and len(state) >= 32
    cookie = {auth.STATE_COOKIE: first.cookies[auth.STATE_COOKIE]}
    assert auth.finish_oauth(_Req(cookie), state) == UID
    assert auth.finish_oauth(_Req(cookie), other_state) is None
    assert auth.finish_oauth(_Req(), state) is None
    assert auth.finish_oauth(_Req(cookie), None) is None


# ---------------------------------------------------------------------------
# Every bound app's real routes
# ---------------------------------------------------------------------------

# (method, path, extra fields) of browser writes that must require the signed-in session.
# The account and extra fields are sent both as query parameters and as form fields.
SESSION_ROUTES = {
    "omi-twitter-chat-tools-app": [("POST", "/disconnect", {})],
    "omi-google-calendar-app": [
        ("POST", "/disconnect", {}),
        ("POST", "/update-calendar", {"calendar_id": "primary"}),
    ],
    "omi-hive-app": [
        ("POST", "/disconnect", {}),
        ("POST", "/settings/api-key", {"api_key": "synthetic"}),
        ("POST", "/settings/default-project", {"project_id": "p", "project_name": "P"}),
    ],
    "omi-linear-app": [
        ("POST", "/disconnect", {}),
        ("POST", "/settings/default-team", {"team_id": "t", "team_name": "T"}),
    ],
    "omi-dropbox-app": [
        ("POST", "/disconnect", {}),
        ("POST", "/settings", {"folder_name": "Omi"}),
    ],
    "omi-notion-app": [("POST", "/disconnect", {})],
    "omi-whoop-app": [("POST", "/disconnect", {})],
}
# GET pages that render per-account settings or start OAuth.
PAGE_ROUTES = {
    "omi-slack-app": ["/", "/auth"],
    "omi-clickup-app": ["/", "/auth"],
    "omi-github-app": ["/", "/auth"],
    "omi-twitter-chat-tools-app": ["/", "/auth/twitter"],
    "omi-google-calendar-app": ["/", "/auth/google"],
    "omi-hive-app": ["/"],
    "omi-linear-app": ["/", "/auth/linear"],
    "omi-dropbox-app": ["/", "/auth/dropbox"],
    "omi-notion-app": ["/", "/auth/notion"],
    "omi-whoop-app": ["/", "/auth/whoop"],
}
# Setup-status routes (the app's setup_completed_url).
STATUS_ROUTES = {
    "omi-twitter-chat-tools-app": "/setup/twitter",
    "omi-slack-app": "/setup-completed",
    "omi-clickup-app": "/setup-completed",
    "omi-github-app": "/setup-completed",
    "omi-google-calendar-app": "/setup/google",
    "omi-hive-app": "/setup/hive",
    "omi-linear-app": "/setup/linear",
    "omi-dropbox-app": "/setup/dropbox",
    "omi-notion-app": "/setup/notion",
    "omi-whoop-app": "/setup/whoop",
}
# OAuth callback paths.
CALLBACKS = {
    "omi-slack-app": "/auth/callback",
    "omi-clickup-app": "/auth/callback",
    "omi-github-app": "/auth/callback",
    "omi-twitter-chat-tools-app": "/auth/twitter/callback",
    "omi-google-calendar-app": "/auth/google/callback",
    "omi-linear-app": "/auth/linear/callback",
    "omi-dropbox-app": "/auth/dropbox/callback",
    "omi-notion-app": "/auth/notion/callback",
    "omi-whoop-app": "/auth/whoop/callback",
}
# Backend webhooks keyed by the uid query value: path -> raw body?
WEBHOOKS = {
    "omi-slack-app": {"/webhook": False},
    "omi-clickup-app": {"/webhook": False},
    "omi-dropbox-app": {"/conversation": False, "/audio": True},
}
# Chat-tool routes outside /tools/*.
EXTRA_TOOL_ROUTES = {
    "omi-slack-app": {"/api/send_message", "/api/search_messages", "/api/search_channels"},
}

_REAL_PREFIXES = ("fastapi", "starlette", "pydantic", "pydantic_core", "typing_extensions", "anyio", "jinja2")


def _permissive(name: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = []

    def _missing(attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        return mock.MagicMock(name=f"{name}.{attr}")

    module.__getattr__ = _missing
    return module


class _StubFinder:
    """Stub any module that is neither stdlib, a real web-stack package nor this app's own models/auth."""

    def __init__(self, app_dir: Path):
        self.app_dir = app_dir

    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top in sys.stdlib_module_names or top.startswith(_REAL_PREFIXES):
            return None
        if top in ("omi_plugin_auth", "models", "omi_plugin_sdk"):
            return None
        return importlib.util.spec_from_loader(name, loader=self)

    def create_module(self, spec):
        return _permissive(spec.name)

    def exec_module(self, module):
        return None


# Provider client settings read at import time; values are inert placeholders.
PROVIDER_ENV = {
    f"{provider}_{suffix}": "synthetic"
    for provider in ("TWITTER", "GOOGLE", "NOTION", "DROPBOX", "LINEAR", "WHOOP", "SLACK", "CLICKUP")
    for suffix in ("CLIENT_ID", "CLIENT_SECRET", "APP_KEY", "APP_SECRET")
}


def _load_app(app_name: str):
    app_dir = PLUGINS / app_name
    saved_modules, saved_path, saved_cwd = dict(sys.modules), list(sys.path), os.getcwd()
    finder = _StubFinder(app_dir)
    for local in [name for name in sys.modules if name.split(".")[0] in ("omi_plugin_auth", "models", "db")]:
        sys.modules.pop(local, None)
    sys.meta_path.insert(0, finder)
    sys.path[:0] = [str(app_dir), str(PLUGINS / "omi-plugin-sdk" / "src")]
    os.chdir(app_dir)
    try:
        with mock.patch.dict(os.environ, PROVIDER_ENV):
            module = _load_by_path(f"plugin_main_{app_name.replace('-', '_')}", app_dir / "main.py")
    finally:
        sys.meta_path.remove(finder)
        sys.path[:] = saved_path
        os.chdir(saved_cwd)
        loaded = dict(sys.modules)
        sys.modules.clear()
        sys.modules.update(saved_modules)
        app_auth = loaded.get("omi_plugin_auth")
    return module, app_auth


@pytest.fixture(scope="module", params=sorted(BOUND_APPS))
def bound_app(request):
    module, app_auth = _load_app(request.param)
    return request.param, module, app_auth


def _api_routes(module):
    from fastapi.routing import APIRoute

    return [route for route in module.app.routes if isinstance(route, APIRoute)]


def _dependency_calls(route):
    return {dependency.call for dependency in route.dependant.dependencies}


def test_every_tool_route_requires_a_signed_call(bound_app):
    name, module, app_auth = bound_app
    if name in LEGACY_TOOL_AUTH:
        return
    extra = EXTRA_TOOL_ROUTES.get(name, set())
    tool_routes = [route for route in _api_routes(module) if route.path.startswith("/tools/") or route.path in extra]
    assert {route.path for route in tool_routes} >= extra, name
    if name != "omi-clickup-app":
        assert tool_routes, name
    client = TestClient(module.app)
    for route in tool_routes:
        assert app_auth.require_tool_call in _dependency_calls(route), (name, route.path)
        body = {"uid": UID, "app_id": APP_ID, "tool_name": route.path.rsplit("/", 1)[-1]}
        assert _post_json(client, route.path, body).status_code == 401, (name, route.path)
        mismatched = _signed(route.path, body, uid=OTHER)
        assert _post_json(client, route.path, body, mismatched).status_code == 401, (name, route.path)
        signed = _post_json(client, route.path, body, _signed(route.path, body))
        assert signed.status_code not in (401, 403, 503), (name, route.path, signed.status_code)


def test_backend_webhooks_require_a_signed_call(bound_app):
    name, module, app_auth = bound_app
    client = TestClient(module.app)
    for path, raw in WEBHOOKS.get(name, {}).items():
        route = next(route for route in _api_routes(module) if route.path == path)
        expected = app_auth.require_query_raw_delivery if raw else app_auth.require_query_delivery
        assert expected in _dependency_calls(route), (name, path)
        if raw:
            data = b"\x00\x01"
            assert client.post(path, content=data, params={"uid": UID}).status_code == 401
            headers = SIGNER.raw_delivery_headers(UID, f"{BASE}{path}?uid={UID}", data)
            assert client.post(path, content=data, headers=headers, params={"uid": OTHER}).status_code == 401
            signed = client.post(path, content=data, headers=headers, params={"uid": UID})
        else:
            body = WEBHOOK_BODIES.get(path, {"session_id": UID, "segments": []})
            assert _post_json(client, path, body, None, {"uid": UID}).status_code == 401
            headers = _signed(path, body, query=f"uid={UID}")
            assert _post_json(client, path, body, headers, {"uid": OTHER}).status_code == 401
            # A not-connected account ends the handler before any provider call.
            with mock.patch.object(module, "get_valid_access_token", return_value=None, create=True):
                signed = _post_json(client, path, body, headers, {"uid": UID})
        assert signed.status_code not in (401, 403, 422, 503), (name, path, signed.status_code)


# A minimal valid finalized conversation, as the backend sends it.
CONVERSATION = {
    "id": "conversation-1",
    "created_at": "2026-12-01T10:00:00+00:00",
    "structured": {"title": "Standup", "overview": "Short sync.", "action_items": []},
    "transcript_segments": [{"text": "hi", "speaker": "SPEAKER_00", "is_user": True, "start": 0.0, "end": 1.0}],
}
WEBHOOK_BODIES = {"/conversation": CONVERSATION}


def test_signed_conversation_webhook_is_processed():
    module, _ = _load_app("omi-dropbox-app")
    client = TestClient(module.app)
    seen = []
    with mock.patch.object(module, "get_valid_access_token", side_effect=lambda uid: seen.append(uid)):
        headers = _signed("/conversation", CONVERSATION, query=f"uid={UID}")
        response = _post_json(client, "/conversation", CONVERSATION, headers, {"uid": UID})
        assert response.status_code == 200, response.text
        assert seen == [UID]
        tampered = {**CONVERSATION, "id": "conversation-2"}
        assert _post_json(client, "/conversation", tampered, headers, {"uid": UID}).status_code == 401
        moved = _signed("/audio", CONVERSATION, query=f"uid={UID}")
        assert _post_json(client, "/conversation", CONVERSATION, moved, {"uid": UID}).status_code == 401
    assert seen == [UID]


def test_setup_status_discloses_nothing_without_a_status_grant(bound_app):
    name, module, app_auth = bound_app
    path = STATUS_ROUTES[name]
    route = next(route for route in _api_routes(module) if route.path == path)
    assert route.methods == {"GET"}, (name, path)
    client = TestClient(module.app, follow_redirects=False)
    for params in (
        {"uid": UID},
        {"uid": UID, "omi_token": _launch_token(path, OTHER, "status")},
        {"uid": UID, "omi_token": _launch_token(path)},
        {"uid": UID, "omi_token": "expired-or-invalid"},
    ):
        denied = client.get(path, params=params)
        assert denied.status_code == 401, (name, path, params, denied.status_code)
        assert "is_setup_completed" not in denied.text, (name, path)
    url = SIGNER.setup_url(BASE + path, UID, "status")
    assert client.get(url.removeprefix(BASE) + f"&uid={UID}").status_code == 401
    allowed = client.get(url.removeprefix(BASE))
    assert allowed.status_code == 200, (name, path, allowed.status_code, allowed.text)
    assert "is_setup_completed" in allowed.json(), (name, path)


def _session_cookie(app_auth) -> dict:
    return {app_auth.SESSION_COOKIE: app_auth.start_session(_Resp(), UID).cookies[app_auth.SESSION_COOKIE]}


def test_settings_writes_require_the_signed_in_session(bound_app):
    name, module, app_auth = bound_app
    for method, path, extra in SESSION_ROUTES.get(name, []):
        client = TestClient(module.app, follow_redirects=False)

        def send(uid):
            fields = {"uid": uid, **extra}
            return client.request(method, path, params=fields, data=fields)

        assert send(UID).status_code == 401, (name, path)
        client.cookies.update(_session_cookie(app_auth))
        assert send(OTHER).status_code == 401, (name, path)
        allowed = send(UID)
        assert allowed.status_code not in (401, 403, 503), (name, path, allowed.status_code)


@pytest.mark.parametrize("app_name", ["slack", "clickup", "github"])
def test_own_settings_cookie_apps_accept_the_omi_session(app_name, monkeypatch):
    """Opening settings from Omi signs the browser in, so its buttons must work without the OAuth cookie."""
    monkeypatch.setenv(f"{app_name.upper()}_SETTINGS_SECRET", "synthetic")
    with mock.patch.dict(sys.modules, {"omi_plugin_auth": auth}):
        settings = _load_by_path(
            f"{app_name}_settings_auth_under_test", PLUGINS / f"omi-{app_name}-app" / f"{app_name}_settings_auth.py"
        )
    signed_in = types.SimpleNamespace(cookies=_session_cookie(auth))
    assert settings.require_settings_session(signed_in, UID) is None
    tampered = {name: value[:-1] + ("0" if value[-1] != "0" else "1") for name, value in signed_in.cookies.items()}
    for cookies, uid in ((signed_in.cookies, OTHER), (signed_in.cookies, ""), (tampered, UID), ({}, UID)):
        with pytest.raises(HTTPException) as refused:
            settings.require_settings_session(types.SimpleNamespace(cookies=cookies), uid)
        assert refused.value.status_code == 401


def test_settings_pages_need_a_grant_or_the_session(bound_app):
    name, module, app_auth = bound_app
    for path in PAGE_ROUTES.get(name, []):
        client = TestClient(module.app, follow_redirects=False)
        assert client.get(path, params={"uid": UID}).status_code == 401, (name, path)
        bad_grant = _launch_token(path, OTHER)
        assert client.get(path, params={"uid": UID, "omi_token": bad_grant}).status_code == 401, (name, path)
        granted = client.get(path, params={"uid": UID, "omi_token": _launch_token(path)})
        assert granted.status_code not in (401, 403, 503), (name, path, granted.status_code)
        assert app_auth.SESSION_COOKIE in granted.cookies, (name, path)
        # Opening a fresh grant with an existing same-account session must still consume that grant.
        fresh_grant = _launch_token(path)
        reused = client.get(path, params={"uid": UID, "omi_token": fresh_grant})
        assert reused.status_code not in (401, 403, 503), (name, path, reused.status_code)
        other_browser = TestClient(module.app, follow_redirects=False)
        assert other_browser.get(path, params={"uid": UID, "omi_token": fresh_grant}).status_code == 401, (name, path)


def test_oauth_callback_takes_the_account_from_the_starting_browser(bound_app):
    name, module, app_auth = bound_app
    path = CALLBACKS.get(name)
    if path is None:
        return
    client = TestClient(module.app, follow_redirects=False)
    for state in (UID, f"{UID}:abc", "random-state"):
        response = client.get(path, params={"code": "c", "state": state})
        assert 400 <= response.status_code < 500, (name, state, response.status_code)


# ---------------------------------------------------------------------------
# Full OAuth round trip on apps whose provider client is a module global
# ---------------------------------------------------------------------------

# app -> (client attribute, provider responses for a successful callback)
OAUTH_FLOWS = {
    "omi-slack-app": (
        "slack_client",
        {
            "exchange_code_for_token": {"access_token": "provider-token", "team_id": "T1", "team_name": "Team"},
            "list_channels": [],
        },
    ),
    "omi-clickup-app": (
        "clickup_client",
        {"exchange_code_for_token": {"access_token": "provider-token"}, "get_authorized_user": {"id": 7}, "get_workspaces": []},
    ),
    "omi-github-app": (
        "github_client",
        {"exchange_code_for_token": {"access_token": "provider-token"}, "get_user_info": {"login": "octo"}, "list_user_repos": []},
    ),
}


@pytest.fixture(params=sorted(OAUTH_FLOWS))
def oauth_flow(request, monkeypatch):
    name = request.param
    attr, replies = OAUTH_FLOWS[name]
    module, app_auth = _load_app(name)
    # Each app's own settings-cookie module is stubbed by the loader; give it inert values.
    monkeypatch.setattr(module, "COOKIE_NAME", "legacy_settings")
    monkeypatch.setattr(module, "session_value", lambda uid: "legacy")
    monkeypatch.setattr(module, "session_matches", lambda request, uid: False)
    client = getattr(module, attr)
    monkeypatch.setattr(
        client, "get_authorization_url", lambda redirect_uri, state: f"https://provider.invalid/authorize?state={state}"
    )
    for method, value in replies.items():
        monkeypatch.setattr(client, method, mock.MagicMock(return_value=value))
    storage = mock.MagicMock()
    storage.get_user.return_value = None
    monkeypatch.setattr(module, "SimpleUserStorage", storage)
    return name, module, app_auth, client, storage


def _start(module, uid=UID):
    browser = TestClient(module.app, base_url="https://testserver", follow_redirects=False)
    started = browser.get("/auth", params={"uid": uid, "omi_token": _launch_token("/auth", uid)})
    assert started.status_code in (302, 303, 307), started.status_code
    state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
    return browser, state


def test_oauth_round_trip_binds_the_starting_browser_account(oauth_flow):
    name, module, app_auth, client, storage = oauth_flow
    browser, state = _start(module)
    assert UID not in state and len(state) >= 32, name
    finished = browser.get("/auth/callback", params={"code": "c", "state": state})
    assert finished.status_code == 200, (name, finished.status_code, finished.text)
    storage.save_user.assert_called_once()
    assert storage.save_user.call_args.kwargs["uid"] == UID, name
    assert app_auth.STATE_COOKIE not in browser.cookies, name


def test_oauth_callback_in_another_browser_is_rejected(oauth_flow):
    name, module, app_auth, client, storage = oauth_flow
    _, victim_state = _start(module, UID)
    attacker, _ = _start(module, OTHER)
    for browser in (TestClient(module.app, base_url="https://testserver", follow_redirects=False), attacker):
        response = browser.get("/auth/callback", params={"code": "c", "state": victim_state})
        assert response.status_code == 400, (name, response.status_code)
    client.exchange_code_for_token.assert_not_called()
    storage.save_user.assert_not_called()


def test_github_settings_page_without_grant_leaks_nothing():
    module, _ = _load_app("omi-github-app")
    storage = mock.MagicMock()
    storage.get_user.return_value = {
        "access_token": "victim-token",
        "github_username": "victim-login",
        "available_repos": [{"full_name": "victim/private-repo", "private": True}],
        "selected_repo": "victim/private-repo",
        "agent_api_keys": {"cursor": "sk-victim-agent-key"},
    }
    storage.is_authenticated.return_value = True
    storage.has_selected_repo.return_value = True
    client = TestClient(module.app, base_url="https://testserver", follow_redirects=False)
    with mock.patch.object(module, "SimpleUserStorage", storage):
        for path in ("/", "/auth", "/setup-completed"):
            response = client.get(path, params={"uid": UID})
            assert response.status_code == 401, (path, response.status_code)
            for secret in ("victim-login", "victim/private-repo", "sk-victim", "is_setup_completed", "provider.invalid"):
                assert secret not in response.text, (path, secret)
            assert "location" not in response.headers, path
    storage.get_user.assert_not_called()
    assert client.get("/").json()["status"] == "active"
