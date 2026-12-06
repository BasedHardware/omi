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
import types
from pathlib import Path
from unittest import mock

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

PLUGINS = Path(__file__).resolve().parent
REPO = PLUGINS.parent
REFERENCE = PLUGINS / "omi-twitter-chat-tools-app" / "omi_plugin_auth.py"
APP_ID = "synthetic-plugin-app"
KEY = "synthetic-plugin-signing-key-at-least-32-bytes"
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
}


def _load_by_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


transport_module = _load_by_path("backend_plugin_transport", REPO / "backend" / "utils" / "plugin_transport.py")
SIGNER = transport_module.PluginTransport(APP_ID, BASE, KEY)
auth = _load_by_path("omi_plugin_auth_under_test", REFERENCE)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("OMI_PLUGIN_APP_ID", APP_ID)
    monkeypatch.setenv("OMI_PLUGIN_SIGNING_KEY", KEY)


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


def _module_app() -> FastAPI:
    app = FastAPI()

    @app.post("/tools/act", dependencies=[Depends(auth.require_tool_call)])
    async def act(request: Request):
        return {"uid": (await request.json())["uid"]}

    @app.post("/webhook", dependencies=[Depends(auth.require_query_delivery)])
    async def webhook(uid: str):
        return {"uid": uid}

    @app.post("/audio", dependencies=[Depends(auth.require_query_raw_delivery)])
    async def audio(uid: str):
        return {"uid": uid}

    return app


MODULE_CLIENT = TestClient(_module_app())
BODY = {"uid": UID, "text": "héllo", "geolocation": {"lat": 1.5}}


def test_signed_tool_call_is_accepted():
    response = _post_json(MODULE_CLIENT, "/tools/act", BODY, _signed("/tools/act", BODY))
    assert response.status_code == 200 and response.json() == {"uid": UID}


@pytest.mark.parametrize(
    "headers, body",
    [
        ({}, BODY),
        (_signed("/tools/act", BODY, uid=OTHER), BODY),
        (_signed("/tools/act", {**BODY, "uid": OTHER}, uid=OTHER), BODY),
        (_signed("/tools/act", BODY), {**BODY, "text": "changed"}),
        (_signed("/tools/act", {**BODY, "uid": OTHER}), {**BODY, "uid": OTHER}),
        (_signed("/tools/other", BODY), BODY),
        (_signed("/tools/act", BODY, method="PUT"), BODY),
        ({"X-Omi-Plugin-Authorization": "not-a-token"}, BODY),
    ],
)
def test_unsigned_or_mismatched_tool_calls_are_rejected(headers, body):
    assert _post_json(MODULE_CLIENT, "/tools/act", body, headers).status_code == 401


def _forge(claims: dict, key: str = KEY, alg: str = "HS256") -> str:
    import jwt

    if alg == "none":
        header = auth._b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
        payload = auth._b64encode(json.dumps(claims).encode())
        return f"{header}.{payload}."
    return jwt.encode(claims, key, algorithm=alg)


def _delivery_claims(**overrides) -> dict:
    now = int(time.time())
    claims = {
        "iss": auth.ISSUER,
        "aud": APP_ID,
        "sub": UID,
        "scope": "delivery",
        "iat": now,
        "exp": now + 600,
        "jti": "j",
        "path": "/tools/act",
        "method": "POST",
        "sha256": hashlib.sha256(auth.canonical_json(BODY)).hexdigest(),
    }
    claims.update(overrides)
    return claims


@pytest.mark.parametrize(
    "token",
    [
        _forge(_delivery_claims(exp=int(time.time()) - 3600)),
        _forge(_delivery_claims(aud="another-app")),
        _forge(_delivery_claims(iss="someone-else")),
        _forge(_delivery_claims(scope="setup")),
        _forge(_delivery_claims(), key="a-different-key-that-is-also-32-bytes-long"),
        _forge(_delivery_claims(), alg="none"),
        _forge(_delivery_claims(), alg="HS512"),
    ],
)
def test_forged_expired_or_misdirected_tokens_are_rejected(token):
    response = _post_json(MODULE_CLIENT, "/tools/act", BODY, {"X-Omi-Plugin-Authorization": token})
    assert response.status_code == 401


def test_unconfigured_plugin_fails_closed(monkeypatch):
    monkeypatch.delenv("OMI_PLUGIN_SIGNING_KEY")
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY).status_code == 503
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY, _signed("/tools/act", BODY)).status_code == 503
    monkeypatch.setenv("OMI_PLUGIN_SIGNING_KEY", "too-short")
    assert _post_json(MODULE_CLIENT, "/tools/act", BODY, _signed("/tools/act", BODY)).status_code == 503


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


def test_raw_audio_webhook_binds_the_exact_bytes():
    data = b"\x00\x01\x02audio"
    headers = SIGNER.raw_delivery_headers(UID, f"{BASE}/audio?uid={UID}", data)
    ok = MODULE_CLIENT.post("/audio", content=data, headers=headers, params={"uid": UID})
    assert ok.status_code == 200
    tampered = MODULE_CLIENT.post("/audio", content=data + b"x", headers=headers, params={"uid": UID})
    assert tampered.status_code == 401


class _Req:
    def __init__(self, cookies=None):
        self.cookies = cookies or {}


class _Resp:
    def __init__(self):
        self.cookies = {}

    def set_cookie(self, name, value, **kwargs):
        assert kwargs["httponly"] and kwargs["secure"] and kwargs["samesite"] == "lax"
        self.cookies[name] = value

    def delete_cookie(self, name, **kwargs):
        self.cookies.pop(name, None)


def test_settings_page_needs_a_fresh_grant_or_the_session():
    grant = SIGNER.token(UID, "setup")
    assert auth.page_account(_Req(), UID, None) is None
    assert auth.page_account(_Req(), UID, grant) == UID
    assert auth.page_account(_Req(), OTHER, grant) is None
    assert auth.page_account(_Req(), UID, SIGNER.token(UID, "status")) is None
    assert auth.page_account(_Req(), UID, SIGNER.token(UID, "setup", ttl=-120)) is None
    assert auth.page_account(_Req(), UID, grant) is None, "a setup grant starts one session only"

    response = auth.start_session(_Resp(), UID)
    session = {auth.SESSION_COOKIE: response.cookies[auth.SESSION_COOKIE]}
    assert auth.page_account(_Req(session), UID, None) == UID
    assert auth.page_account(_Req(session), OTHER, None) is None


def test_session_is_required_for_the_same_account():
    session = {auth.SESSION_COOKIE: auth.start_session(_Resp(), UID).cookies[auth.SESSION_COOKIE]}
    assert auth.require_session(_Req(session), UID) == UID
    for request, uid in [
        (_Req(), UID),
        (_Req(session), OTHER),
        (_Req({auth.SESSION_COOKIE: session[auth.SESSION_COOKIE] + "0"}), UID),
        (_Req({auth.SESSION_COOKIE: f"{auth._b64encode(OTHER.encode())}.9999999999.00"}), OTHER),
        (_Req({auth.SESSION_COOKIE: "x.٣.y"}), UID),
    ]:
        with pytest.raises(auth.HTTPException) as raised:
            auth.require_session(request, uid)
        assert raised.value.status_code == 401
    with mock.patch.object(auth.time, "time", return_value=time.time() + auth.SESSION_TTL_SECONDS + 1):
        with pytest.raises(auth.HTTPException):
            auth.require_session(_Req(session), UID)


class _StatusReq(_Req):
    def __init__(self, query=None, cookies=None):
        super().__init__(cookies)
        from starlette.datastructures import QueryParams

        self.query_params = QueryParams(query or [])


def test_setup_status_needs_a_status_grant_or_the_session():
    grant = SIGNER.token(UID, "status")
    assert auth.require_status(_StatusReq([("omi_token", grant)]), UID) == UID
    assert auth.require_status(_StatusReq([("omi_token", grant)]), UID) == UID, "the app polls the same URL"
    session = {auth.SESSION_COOKIE: auth.start_session(_Resp(), UID).cookies[auth.SESSION_COOKIE]}
    assert auth.require_status(_StatusReq(cookies=session), UID) == UID
    for request, uid in [
        (_StatusReq(), UID),
        (_StatusReq([("omi_token", grant)]), OTHER),
        (_StatusReq([("omi_token", grant)]), None),
        (_StatusReq([("omi_token", SIGNER.token(UID, "setup"))]), UID),
        (_StatusReq([("omi_token", SIGNER.token(UID, "status", ttl=-120))]), UID),
        (_StatusReq([("omi_token", grant), ("omi_token", grant)]), UID),
        (_StatusReq([("omi_token", "not-a-token")]), UID),
        (_StatusReq(cookies=session), OTHER),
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
    "omi-google-calendar-app": "/setup/google",
    "omi-hive-app": "/setup/hive",
    "omi-linear-app": "/setup/linear",
    "omi-dropbox-app": "/setup/dropbox",
    "omi-notion-app": "/setup/notion",
    "omi-whoop-app": "/setup/whoop",
}
# OAuth callback paths.
CALLBACKS = {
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
        {"uid": UID, "omi_token": SIGNER.token(OTHER, "status")},
        {"uid": UID, "omi_token": SIGNER.token(UID, "setup")},
        {"uid": UID, "omi_token": SIGNER.token(UID, "status", ttl=-120)},
    ):
        denied = client.get(path, params=params)
        assert denied.status_code == 401, (name, path, params, denied.status_code)
        assert "is_setup_completed" not in denied.text, (name, path)
    # The backend's setup check: the status URL it builds, then its own uid appended.
    url = SIGNER.setup_url(BASE + path, UID, "status")
    allowed = client.get(url.removeprefix(BASE) + f"&uid={UID}")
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


def test_settings_pages_need_a_grant_or_the_session(bound_app):
    name, module, app_auth = bound_app
    for path in PAGE_ROUTES.get(name, []):
        client = TestClient(module.app, follow_redirects=False)
        assert client.get(path, params={"uid": UID}).status_code == 401, (name, path)
        bad_grant = SIGNER.token(OTHER, "setup")
        assert client.get(path, params={"uid": UID, "omi_token": bad_grant}).status_code == 401, (name, path)
        granted = client.get(path, params={"uid": UID, "omi_token": SIGNER.token(UID, "setup")})
        assert granted.status_code not in (401, 403, 503), (name, path, granted.status_code)
        assert app_auth.SESSION_COOKIE in granted.cookies, (name, path)


def test_oauth_callback_takes_the_account_from_the_starting_browser(bound_app):
    name, module, app_auth = bound_app
    path = CALLBACKS.get(name)
    if path is None:
        return
    client = TestClient(module.app, follow_redirects=False)
    for state in (UID, f"{UID}:abc", "random-state"):
        response = client.get(path, params={"code": "c", "state": state})
        assert 400 <= response.status_code < 500, (name, state, response.status_code)
