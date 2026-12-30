"""Tests for ``backend.routers.auth._validate_redirect_uri``.

The validator must accept every ``redirect_uri`` shape the Omi clients
already use today (mobile, desktop, named-bundle desktop builds, CLI) and
reject anything that could leak the OAuth code off-device. These tests
serve as a regression guard — if the allowlist tightens in a way that
rejects an existing client's URI, CI will fail here before any deploy.

Mapping to real-world clients:

* ``omi://auth/callback``                — Flutter app (``app/lib/services/auth_service.dart``)
* ``omi-computer://auth/callback``       — desktop prod build
* ``omi-computer-dev://auth/callback``   — desktop dev build (``Desktop/Info.plist``)
* ``omi-fix-rewind://auth/callback``     — example named test bundle
* ``com.omi.app://auth/callback``        — reverse-DNS form (RFC 8252-recommended)
* ``http://127.0.0.1:PORT/callback``     — omi-cli loopback server
* ``http://localhost:PORT/callback``     — omi-cli loopback (alt)
* ``http://[::1]:PORT/callback``         — IPv6 loopback
"""

from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

# Backend modules expect ENCRYPTION_SECRET to be set at import time.
os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_test_secret_for_redirect_uri_validation_unit_test_only",
)
os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("BASE_API_URL", "http://localhost:8080")

# Pre-mock heavy deps before importing the module under test (Python 3.9 compat —
# database.redis_db uses dict | None syntax that requires 3.10+).
BACKEND_DIR = Path(__file__).resolve().parents[2]


def _ensure_package(name, path):
    module = sys.modules.get(name)
    if module is None or not hasattr(module, "__path__"):
        module = types.ModuleType(name)
        sys.modules[name] = module
    module.__path__ = [str(path)]

    if "." in name:
        parent_name, attr_name = name.rsplit(".", 1)
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, attr_name, module)

    return module


def _install_module(name):
    module = types.ModuleType(name)
    sys.modules[name] = module
    parent_name, _, attr_name = name.rpartition(".")
    parent = sys.modules.get(parent_name)
    if parent is not None:
        setattr(parent, attr_name, module)
    return module


_ensure_package("database", BACKEND_DIR / "database")
_ensure_package("utils", BACKEND_DIR / "utils")
_ensure_package("firebase_admin", BACKEND_DIR / "tests")

firebase_admin_stub = _install_module("firebase_admin")
firebase_admin_stub.__path__ = []
firebase_auth_stub = _install_module("firebase_admin.auth")
firebase_auth_stub.verify_id_token = MagicMock()

jwt_stub = _install_module("jwt")
jwt_stub.__path__ = []
jwt_stub.encode = MagicMock(return_value="test-jwt")
jwt_algorithms_stub = _install_module("jwt.algorithms")
jwt_algorithms_stub.RSAAlgorithm = MagicMock()

python_multipart_stub = _install_module("python_multipart")
python_multipart_stub.__version__ = "0.0.20"

redis_stub = _install_module("database.redis_db")
redis_stub.set_auth_session = MagicMock()
redis_stub.consume_auth_session = MagicMock()
redis_stub.set_auth_code = MagicMock()
redis_stub.consume_auth_code = MagicMock()

http_client_stub = _install_module("utils.http_client")
http_client_stub.get_auth_client = MagicMock()

log_sanitizer_stub = _install_module("utils.log_sanitizer")
log_sanitizer_stub.sanitize = MagicMock(side_effect=lambda value: value)

jwt_stub = _install_module("jwt")
jwt_stub.__path__ = []
jwt_stub.encode = MagicMock(return_value="test-client-secret")
jwt_stub.decode = MagicMock(return_value={})
jwt_stub.get_unverified_header = MagicMock(return_value={"kid": "test-key"})

jwt_algorithms_stub = _install_module("jwt.algorithms")
jwt_algorithms_stub.RSAAlgorithm = MagicMock()
jwt_algorithms_stub.RSAAlgorithm.from_jwk = MagicMock(return_value="test-public-key")

try:
    import jinja2  # noqa: F401
except ImportError:
    _templating_mod = types.ModuleType("fastapi.templating")
    _templating_mod.Jinja2Templates = MagicMock(return_value=MagicMock())
    sys.modules["fastapi.templating"] = _templating_mod

# Allow importing ``backend.routers.auth`` without running the full backend
# entrypoint — same trick the rest of tests/unit uses.
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from routers import auth as auth_module  # noqa: E402
from routers.auth import _validate_redirect_uri  # noqa: E402

# ---------------------------------------------------------------------------
# Acceptance — every shape an existing Omi client uses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "uri",
    [
        # Flutter mobile
        "omi://auth/callback",
        # Desktop prod
        "omi-computer://auth/callback",
        # Desktop dev (Desktop/Info.plist)
        "omi-computer-dev://auth/callback",
        # Named test bundle (CLAUDE.md "omi-{anything}" convention)
        "omi-fix-rewind://auth/callback",
        # Mobile beta and dev builds (environment_profile.dart)
        "omi-beta://auth/callback",
        "omi-dev://auth/callback",
        # Schemes are case-insensitive
        "OMI://auth/callback",
        # CLI loopback — IPv4 numeric
        "http://127.0.0.1:8765/callback",
        # CLI loopback — hostname
        "http://localhost:5000/callback",
        # CLI loopback — IPv6
        "http://[::1]:5000/callback",
        # Custom scheme without a path (degenerate but valid)
        "omi://",
        # Custom scheme carrying its own state in the query
        "omi-computer://auth/callback?from=settings",
    ],
)
def test_validator_accepts_every_known_client_shape(uri: str) -> None:
    # Should not raise for anything an Omi client actually sends.
    _validate_redirect_uri(uri)


# ---------------------------------------------------------------------------
# Rejection — every shape a malicious caller might try
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "uri",
    [
        # Empty / whitespace
        "",
        "   ",
        # Garbage with no scheme
        "auth/callback",
        # https — would leak code off-device
        "https://attacker.example.com/cb",
        "https://localhost/cb",  # https NEVER allowed, even on loopback
        # http — non-loopback hostname rejected
        "http://attacker.example.com/cb",
        "http://omi.me/cb",
        "http://192.168.1.42/cb",
        # Browser-executable schemes
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
        "blob:http://localhost/abc",
        "filesystem:http://localhost/abc",
        "about:blank",
        # Schemes that do not belong to an Omi app
        "example://auth/callback",
        "com.example.app://auth/callback",
        "com.omi.app://auth/callback",
        "omi2://auth/callback",
        "omirayban://auth/callback",
        "x-omi-app://auth/callback",
        # A browser and urlparse read these differently
        "http://attacker.example.com\\@localhost/cb",
        "http://user@localhost:5000/cb",
        "http://user:pw@127.0.0.1/cb",
        "http://localhost:99999/cb",
        "http://localhost:80a/cb",
        "http://localhost.example.com/cb",
        "http://localhost/c\tb",
        "omi://auth/call back",
        # Malformed scheme
        "://x",
        "1omi://auth/callback",  # scheme must start with a letter
        "omi$://auth/callback",  # ``$`` not allowed in scheme
        # Non-ASCII letters: RFC 3986 forbids these in scheme names. Python's
        # ``str.isalpha`` would accept them — we explicitly use ASCII-only.
        "ômi://auth/callback",
        "омi://auth/callback",  # cyrillic 'о'
    ],
)
def test_validator_rejects_dangerous_or_malformed_uris(uri: str) -> None:
    with pytest.raises(HTTPException) as info:
        _validate_redirect_uri(uri)
    assert info.value.status_code == 400


def test_https_is_never_accepted_even_for_loopback() -> None:
    """RFC 8252 §7.3 explicitly mandates HTTP (not HTTPS) for loopback."""
    with pytest.raises(HTTPException):
        _validate_redirect_uri("https://127.0.0.1:5000/callback")


def test_http_remote_host_rejection_message_mentions_loopback() -> None:
    with pytest.raises(HTTPException) as info:
        _validate_redirect_uri("http://attacker.example.com/cb")
    assert "loopback" in info.value.detail.lower()


def test_code_is_not_issued_for_a_session_with_another_address() -> None:
    """The address is checked again where the code is created."""
    from routers.auth import _auth_code_data_from_session

    session = {'code_challenge': 'a' * 43, 'code_challenge_method': 'S256', 'provider': 'google'}
    with pytest.raises(HTTPException) as info:
        _auth_code_data_from_session('{}', 'example://auth/callback', session)
    assert info.value.status_code == 400
    assert json.loads(_auth_code_data_from_session('{}', 'omi-beta://auth/callback', session))['provider'] == 'google'


def test_default_omi_redirect_unchanged() -> None:
    """The mobile app's exact redirect MUST keep working — most-load-bearing case."""
    _validate_redirect_uri("omi://auth/callback")


# ---------------------------------------------------------------------------
# Auth code binding — redirect_uri is stored in the auth code and enforced
# at /v1/auth/token exchange time (#7020)
# ---------------------------------------------------------------------------

from unittest.mock import AsyncMock

from routers.auth import (  # noqa: E402
    _DEFAULT_MOBILE_REDIRECT,
    _code_challenge_for_verifier,
    _validate_pkce_challenge,
    _verify_pkce_code_verifier,
    auth_authorize,
    auth_token,
)

_PKCE_VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
_PKCE_CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


class TestLegacyBrowserSignIn:
    """Exercise real route validation/rendering; replace only session/provider I/O."""

    @pytest.fixture
    def client(self):
        app = FastAPI()
        app.include_router(auth_module.router)
        with TestClient(app) as client:
            yield client

    @pytest.mark.parametrize("provider", ["google", "apple"])
    def test_legacy_browser_gets_safe_recovery_without_starting_auth(self, client, provider):
        with patch.object(auth_module, "set_auth_session") as session, patch.object(
            auth_module, "set_auth_code"
        ) as code, patch.object(auth_module, "_google_auth_redirect") as google, patch.object(
            auth_module, "_apple_auth_redirect"
        ) as apple:
            response = client.get(
                "/v1/auth/authorize",
                params={
                    "provider": provider,
                    "redirect_uri": "omi://auth/callback",
                    "state": '<script>private-state</script>',
                },
                headers={"Accept": "application/xhtml+xml, text/html, */*;q=0.8"},
            )
        assert response.status_code == 400
        assert response.headers["content-type"].startswith("text/html")
        assert 'href="https://macos.omi.me"' in response.text
        assert "Start a new Omi sign-in" in response.text
        assert "private-state" not in response.text
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert response.headers["vary"] == "Accept"
        assert "location" not in response.headers
        assert not response.cookies
        for dependency in (session, code, google, apple):
            dependency.assert_not_called()

    @pytest.mark.parametrize("accept", ["application/json", "*/*", "text/html;q=0"])
    def test_api_missing_pkce_error_is_unchanged(self, client, accept):
        response = client.get(
            "/v1/auth/authorize",
            params={"provider": "google", "redirect_uri": "omi://auth/callback"},
            headers={"Accept": accept},
        )
        assert response.status_code == 400
        assert response.json() == {"detail": "code_challenge is required"}

    @pytest.mark.parametrize("select_account", [None, "true"])
    def test_google_account_chooser_is_opt_in(self, client, select_account):
        params = {
            "provider": "google",
            "redirect_uri": "omi://auth/callback",
            "code_challenge": _PKCE_CHALLENGE,
            "code_challenge_method": "S256",
        }
        if select_account:
            params["select_account"] = select_account
        with patch.object(auth_module, "set_auth_session") as session:
            response = client.get("/v1/auth/authorize", params=params, follow_redirects=False)
        assert response.status_code == 307
        redirect = urlsplit(response.headers["location"])
        assert redirect.hostname == "accounts.google.com"
        query = parse_qs(redirect.query)
        assert query.get("prompt") == (["select_account"] if select_account else None)
        assert query["state"] == [session.call_args.args[0]]
        assert session.call_args.args[1]["code_challenge"] == _PKCE_CHALLENGE

    @pytest.mark.parametrize(
        "overrides",
        [
            {"redirect_uri": "https://attacker.example/callback"},
            {"redirect_uri": "omi-computer://auth/callback"},
            {"provider": "unsupported"},
            {"code_challenge": "short", "code_challenge_method": "S256"},
            {"code_challenge": _PKCE_CHALLENGE, "code_challenge_method": "plain"},
        ],
    )
    def test_other_invalid_requests_do_not_enter_recovery_path(self, client, overrides):
        with patch.object(auth_module, "set_auth_session") as session:
            response = client.get(
                "/v1/auth/authorize",
                params={"provider": "google", "redirect_uri": "omi://auth/callback", **overrides},
                headers={"Accept": "text/html"},
            )
        assert response.status_code == 400
        assert response.headers["content-type"].startswith("application/json")
        session.assert_not_called()

    def test_new_browser_sign_in_keeps_pkce_binding(self, client):
        with patch.object(auth_module, "set_auth_session") as session, patch.object(
            auth_module,
            "_google_auth_redirect",
            new_callable=AsyncMock,
            return_value=RedirectResponse("https://accounts.google.com/test-only"),
        ):
            response = client.get(
                "/v1/auth/authorize",
                params={
                    "provider": "google",
                    "redirect_uri": "omi://auth/callback",
                    "code_challenge": _PKCE_CHALLENGE,
                    "code_challenge_method": "S256",
                },
                headers={"Accept": "text/html"},
                follow_redirects=False,
            )
        assert response.status_code == 307
        stored = session.call_args.args[1]
        assert stored["code_challenge"] == _PKCE_CHALLENGE
        assert stored["code_challenge_method"] == "S256"


class TestPkceBinding:
    """Test that native-app OAuth auth codes are PKCE-bound."""

    def test_rfc7636_s256_vector(self):
        assert _code_challenge_for_verifier(_PKCE_VERIFIER) == _PKCE_CHALLENGE

    @pytest.mark.parametrize(
        ("challenge", "method"),
        [
            (None, "S256"),
            ("short", "S256"),
            (_PKCE_CHALLENGE, None),
            (_PKCE_CHALLENGE, "plain"),
        ],
    )
    def test_validate_pkce_challenge_rejects_missing_or_weak_inputs(self, challenge, method):
        with pytest.raises(HTTPException):
            _validate_pkce_challenge(challenge, method)

    def test_verify_pkce_code_verifier_accepts_matching_pair(self):
        _verify_pkce_code_verifier(_PKCE_VERIFIER, _PKCE_CHALLENGE, "S256")

    def test_verify_pkce_code_verifier_rejects_mismatch(self):
        with pytest.raises(HTTPException) as exc_info:
            _verify_pkce_code_verifier("A" * 64, _PKCE_CHALLENGE, "S256")
        assert exc_info.value.status_code == 400

    def test_authorize_requires_pkce_challenge(self):
        import asyncio

        request = MagicMock()
        with pytest.raises(HTTPException) as exc_info:
            asyncio.get_event_loop().run_until_complete(
                auth_authorize(
                    request=request,
                    provider="google",
                    redirect_uri="omi://auth/callback",
                    state="state",
                )
            )
        assert exc_info.value.status_code == 400
        assert "code_challenge" in exc_info.value.detail

    def test_authorize_stores_pkce_challenge_in_session(self):
        import asyncio

        request = MagicMock()
        with patch("routers.auth.set_auth_session") as mock_set_session, patch(
            "routers.auth._google_auth_redirect",
            new_callable=AsyncMock,
            return_value=MagicMock(),
        ):
            asyncio.get_event_loop().run_until_complete(
                auth_authorize(
                    request=request,
                    provider="google",
                    redirect_uri="omi://auth/callback",
                    state="state",
                    code_challenge=_PKCE_CHALLENGE,
                    code_challenge_method="S256",
                )
            )
        session_data = mock_set_session.call_args[0][1]
        assert session_data["code_challenge"] == _PKCE_CHALLENGE
        assert session_data["code_challenge_method"] == "S256"


class TestAuthCodeBinding:
    """Test that auth codes are bound to redirect_uri at token exchange."""

    def test_token_rejects_redirect_uri_mismatch(self):
        """Verify /v1/auth/token returns 400 when redirect_uri doesn't match stored value."""
        code_data = json.dumps(
            {
                'credentials': json.dumps(
                    {
                        'provider': 'google',
                        'id_token': 'fake-id-token',
                        'access_token': 'fake-access-token',
                        'provider_id': 'google.com',
                    }
                ),
                'redirect_uri': 'omi-computer://auth/callback',
                'code_challenge': _PKCE_CHALLENGE,
                'code_challenge_method': 'S256',
            }
        )

        with patch('routers.auth.consume_auth_code', return_value=code_data):
            import asyncio

            request = MagicMock()

            with pytest.raises(HTTPException) as exc_info:
                asyncio.get_event_loop().run_until_complete(
                    auth_token(
                        request=request,
                        grant_type='authorization_code',
                        code='test-code',
                        redirect_uri='omi-evil://auth/callback',  # mismatch
                        use_custom_token=False,
                    )
                )
            assert exc_info.value.status_code == 400
            assert 'mismatch' in exc_info.value.detail

    def test_token_accepts_matching_redirect_uri(self):
        """Verify /v1/auth/token succeeds when redirect_uri matches stored value."""
        code_data = json.dumps(
            {
                'credentials': json.dumps(
                    {
                        'provider': 'google',
                        'id_token': 'fake-id-token',
                        'access_token': 'fake-access-token',
                        'provider_id': 'google.com',
                    }
                ),
                'redirect_uri': 'omi-computer://auth/callback',
                'code_challenge': _PKCE_CHALLENGE,
                'code_challenge_method': 'S256',
            }
        )

        with patch('routers.auth.consume_auth_code', return_value=code_data):
            import asyncio

            request = MagicMock()

            result = asyncio.get_event_loop().run_until_complete(
                auth_token(
                    request=request,
                    grant_type='authorization_code',
                    code='test-code',
                    redirect_uri='omi-computer://auth/callback',  # match
                    use_custom_token=False,
                    code_verifier=_PKCE_VERIFIER,
                )
            )
            assert result['provider'] == 'google'
            assert result['id_token'] == 'fake-id-token'

    @pytest.mark.parametrize(
        ("code_verifier", "expected_detail"),
        [
            (None, "code_verifier"),
            ("A" * 64, "invalid code_verifier"),
        ],
    )
    def test_token_rejects_missing_or_wrong_pkce_verifier(self, code_verifier, expected_detail):
        """PKCE-bound auth codes cannot be exchanged without the matching verifier."""
        code_data = json.dumps(
            {
                'credentials': json.dumps(
                    {
                        'provider': 'google',
                        'id_token': 'fake-id-token',
                        'access_token': 'fake-access-token',
                        'provider_id': 'google.com',
                    }
                ),
                'redirect_uri': 'omi://auth/callback',
                'code_challenge': _PKCE_CHALLENGE,
                'code_challenge_method': 'S256',
            }
        )

        with patch('routers.auth.consume_auth_code', return_value=code_data):
            import asyncio

            request = MagicMock()

            with pytest.raises(HTTPException) as exc_info:
                asyncio.get_event_loop().run_until_complete(
                    auth_token(
                        request=request,
                        grant_type='authorization_code',
                        code='test-code',
                        redirect_uri='omi://auth/callback',
                        use_custom_token=False,
                        code_verifier=code_verifier,
                    )
                )
            assert exc_info.value.status_code == 400
            assert expected_detail in exc_info.value.detail

    def test_token_rejects_new_format_without_pkce_challenge(self):
        """New-format auth codes must be PKCE-bound, even when redirect_uri matches."""
        code_data = json.dumps(
            {
                'credentials': json.dumps(
                    {'provider': 'google', 'id_token': 't', 'access_token': 'a', 'provider_id': 'google.com'}
                ),
                'redirect_uri': 'omi://auth/callback',
            }
        )

        with patch('routers.auth.consume_auth_code', return_value=code_data):
            import asyncio

            request = MagicMock()
            with pytest.raises(HTTPException) as exc_info:
                asyncio.get_event_loop().run_until_complete(
                    auth_token(
                        request=request,
                        grant_type='authorization_code',
                        code='test-code',
                        redirect_uri='omi://auth/callback',
                        use_custom_token=False,
                        code_verifier=_PKCE_VERIFIER,
                    )
                )
            assert exc_info.value.status_code == 400
            assert "code_challenge" in exc_info.value.detail

    def test_token_handles_legacy_format(self):
        """Verify /v1/auth/token still works with legacy code format (no redirect_uri binding)."""
        legacy_data = json.dumps(
            {
                'provider': 'apple',
                'id_token': 'legacy-id-token',
                'access_token': 'legacy-access-token',
                'provider_id': 'apple.com',
            }
        )

        with patch('routers.auth.consume_auth_code', return_value=legacy_data):
            import asyncio

            request = MagicMock()

            result = asyncio.get_event_loop().run_until_complete(
                auth_token(
                    request=request,
                    grant_type='authorization_code',
                    code='legacy-code',
                    redirect_uri='omi://auth/callback',
                    use_custom_token=False,
                )
            )
            assert result['provider'] == 'apple'
            assert result['id_token'] == 'legacy-id-token'

    def test_token_rejects_new_format_without_redirect_uri(self):
        """New-format auth code (has 'credentials' key) must include redirect_uri — fail closed."""
        code_data = json.dumps(
            {
                'credentials': json.dumps(
                    {'provider': 'google', 'id_token': 't', 'access_token': 'a', 'provider_id': 'google.com'}
                ),
                # redirect_uri intentionally missing
            }
        )
        request = MagicMock()
        with patch('routers.auth.consume_auth_code', return_value=code_data):
            import asyncio

            with pytest.raises(HTTPException) as exc_info:
                asyncio.get_event_loop().run_until_complete(
                    auth_token(
                        request=request,
                        grant_type='authorization_code',
                        code='c',
                        redirect_uri='omi://auth/callback',
                        use_custom_token=False,
                    )
                )
            assert exc_info.value.status_code == 400
            assert 'malformed' in exc_info.value.detail.lower()


class TestCallbackTemplateRendering:
    """Test that the callback template receives and uses dynamic redirect_uri."""

    def test_template_uses_dynamic_redirect_uri(self):
        """Verify auth_callback.html renders with the session's redirect_uri, not hardcoded."""
        pytest.importorskip("jinja2")
        from jinja2 import Environment, FileSystemLoader
        import pathlib

        templates_dir = pathlib.Path(__file__).parent.parent.parent / "templates"
        env = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=True)
        template = env.get_template("auth_callback.html")

        html = template.render(
            code="test-auth-code",
            state="test-state",
            redirect_uri="omi-computer://auth/callback",
            redirect_url="omi-computer://auth/callback?code=test-auth-code&state=test-state",
        )

        assert 'omi-computer://auth/callback' in html
        assert "omi://auth/callback" not in html  # hardcoded value must not appear
        assert 'href="omi-computer://auth/callback?code=test-auth-code&amp;state=test-state"' in html
        assert 'const redirectUrl = "omi-computer://auth/callback?code=test-auth-code\\u0026state=test-state"' in html
        assert 'window.location.assign(redirectUrl);' in html

    def test_template_escapes_hostile_redirect_url_in_html_and_javascript(self):
        """The rendered native-link URL cannot break the HTML attribute or inline script."""
        pytest.importorskip("jinja2")
        from jinja2 import Environment, FileSystemLoader
        import pathlib

        templates_dir = pathlib.Path(__file__).parent.parent.parent / "templates"
        env = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=True)
        template = env.get_template("auth_callback.html")

        hostile_code = 'test</script><script>alert(1)'
        hostile_state = 'state"&<script>alert(2)</script>'
        hostile_redirect_url = f'omi://auth/callback?code={hostile_code}&state={hostile_state}'

        html = template.render(
            code=hostile_code,
            state=hostile_state,
            redirect_uri='omi://auth/callback',
            redirect_url=hostile_redirect_url,
        )

        assert '</script><script>alert(1)' not in html
        assert (
            'href="omi://auth/callback?code=test&lt;/script&gt;&lt;script&gt;alert(1)&amp;state=state&#34;&amp;&lt;script&gt;alert(2)&lt;/script&gt;"'
            in html
        )
        redirect_url_line = next(
            line.strip() for line in html.splitlines() if line.strip().startswith("const redirectUrl")
        )
        assert hostile_redirect_url not in redirect_url_line
        assert "\\u003c" in redirect_url_line
        assert "\\u0026" in redirect_url_line
        assert chr(92) + '"' in redirect_url_line

    def test_template_defaults_when_redirect_url_missing(self):
        """Missing redirect_url leaves a safe inert href and empty JavaScript value."""
        pytest.importorskip("jinja2")
        from jinja2 import Environment, FileSystemLoader
        import pathlib

        templates_dir = pathlib.Path(__file__).parent.parent.parent / "templates"
        env = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=True)
        template = env.get_template("auth_callback.html")

        html = template.render(
            code="test-code",
            state="test-state",
        )

        assert 'href="#"' in html
        assert 'const redirectUrl = "";' in html

    def test_template_manual_link_is_usable_without_javascript(self):
        """Native callback URL is present in HTML before script execution."""
        pytest.importorskip("jinja2")
        from jinja2 import Environment, FileSystemLoader
        import pathlib

        templates_dir = pathlib.Path(__file__).parent.parent.parent / "templates"
        env = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=True)
        template = env.get_template("auth_callback.html")

        html = template.render(
            code="test-code",
            state="test-state",
            redirect_uri="omi://auth/callback",
            redirect_url="omi://auth/callback?code=test-code&state=test-state",
        )

        assert 'href="omi://auth/callback?code=test-code&amp;state=test-state"' in html
        assert '.manual-link {\n            display: inline-block;' in html


def test_build_callback_redirect_url_preserves_query_and_fragment():
    from routers.auth import _build_callback_redirect_url

    assert (
        _build_callback_redirect_url("omi://auth/callback?source=mobile#complete", "test-code", "test-state")
        == "omi://auth/callback?source=mobile&code=test-code&state=test-state#complete"
    )


class TestCallbackEndpoints:
    """Test Google and Apple callback endpoints bind auth codes correctly."""

    def test_google_callback_binds_redirect_uri_to_auth_code(self):
        """Google callback wraps credentials with redirect_uri and stores with TTL 300."""
        from routers.auth import auth_callback_google
        import asyncio

        session_data = {
            'provider': 'google',
            'redirect_uri': 'omi-computer://auth/callback',
            'state': 'test-state',
            'flow_type': 'user_auth',
            'code_challenge': _PKCE_CHALLENGE,
            'code_challenge_method': 'S256',
        }
        fake_creds = json.dumps(
            {'provider': 'google', 'id_token': 'tok', 'access_token': 'at', 'provider_id': 'google.com'}
        )

        request = MagicMock()
        with patch('routers.auth.consume_auth_session', return_value=session_data), patch(
            'routers.auth._exchange_provider_code_for_oauth_credentials',
            new_callable=AsyncMock,
            return_value=fake_creds,
        ), patch('routers.auth.set_auth_code') as mock_set_code, patch('routers.auth.templates') as mock_templates:
            mock_templates.TemplateResponse.return_value = MagicMock()
            asyncio.get_event_loop().run_until_complete(
                auth_callback_google(request=request, code='oauth-code', state='session-id')
            )
            mock_set_code.assert_called_once()
            stored_json = mock_set_code.call_args[0][1]
            ttl = mock_set_code.call_args[0][2]
            stored = json.loads(stored_json)
            assert stored['redirect_uri'] == 'omi-computer://auth/callback'
            assert stored['code_challenge'] == _PKCE_CHALLENGE
            assert stored['code_challenge_method'] == 'S256'
            assert 'credentials' in stored
            assert ttl == 300
            callback_context = mock_templates.TemplateResponse.call_args.args[2]
            assert callback_context['redirect_url'].startswith('omi-computer://auth/callback?code=')
            assert callback_context['redirect_url'].endswith('&state=test-state')

    def test_callback_defaults_redirect_uri_when_missing_from_session(self):
        """When session has no redirect_uri, callback falls back to default."""
        from routers.auth import auth_callback_google
        import asyncio

        session_data = {
            'provider': 'google',
            'state': 'test-state',
            'flow_type': 'user_auth',
            'code_challenge': _PKCE_CHALLENGE,
            'code_challenge_method': 'S256',
        }
        fake_creds = json.dumps(
            {'provider': 'google', 'id_token': 't', 'access_token': 'a', 'provider_id': 'google.com'}
        )

        request = MagicMock()
        with patch('routers.auth.consume_auth_session', return_value=session_data), patch(
            'routers.auth._exchange_provider_code_for_oauth_credentials',
            new_callable=AsyncMock,
            return_value=fake_creds,
        ), patch('routers.auth.set_auth_code') as mock_set_code, patch('routers.auth.templates') as mock_templates:
            mock_templates.TemplateResponse.return_value = MagicMock()
            asyncio.get_event_loop().run_until_complete(auth_callback_google(request=request, code='c', state='s'))
            stored = json.loads(mock_set_code.call_args[0][1])
            assert stored['redirect_uri'] == _DEFAULT_MOBILE_REDIRECT
            assert stored['code_challenge'] == _PKCE_CHALLENGE
            callback_context = mock_templates.TemplateResponse.call_args.args[2]
            assert callback_context['redirect_url'].startswith('omi://auth/callback?code=')
            assert callback_context['redirect_url'].endswith('&state=test-state')


class TestTokenEdgeCases:
    """Test token endpoint edge cases: malformed data, single-use codes, credentials-as-dict."""

    def test_custom_token_requires_completed_provider_sign_in(self, monkeypatch):
        import asyncio

        monkeypatch.setenv('FIREBASE_API_KEY', 'test-key')
        response = MagicMock(status_code=200)
        response.json.return_value = {'localId': 'fixture-user'}
        client = MagicMock(post=AsyncMock(return_value=response))
        with patch.object(auth_module, 'get_auth_client', return_value=client), patch.object(
            firebase_auth_stub, 'create_custom_token', create=True
        ) as mint:
            with pytest.raises(ValueError, match='did not complete'):
                asyncio.get_event_loop().run_until_complete(
                    auth_module._generate_custom_token('google', 'fixture-provider-token')
                )

            mint.assert_not_called()

    def test_token_consumes_code_atomically(self):
        """Auth code is single-use — one atomic consume, no get/delete pair."""
        import asyncio

        code_data = json.dumps(
            {'provider': 'google', 'id_token': 't', 'access_token': 'a', 'provider_id': 'google.com'}
        )
        request = MagicMock()

        with patch('routers.auth.consume_auth_code', return_value=code_data) as mock_consume:
            asyncio.get_event_loop().run_until_complete(
                auth_token(
                    request=request,
                    grant_type='authorization_code',
                    code='the-code',
                    redirect_uri='omi://auth/callback',
                    use_custom_token=False,
                )
            )
            mock_consume.assert_called_once_with('the-code')

    def test_token_rejects_expired_code(self):
        """Expired/missing code returns 400."""
        import asyncio

        request = MagicMock()
        with patch('routers.auth.consume_auth_code', return_value=None):
            with pytest.raises(HTTPException) as exc_info:
                asyncio.get_event_loop().run_until_complete(
                    auth_token(
                        request=request,
                        grant_type='authorization_code',
                        code='gone',
                        redirect_uri='omi://auth/callback',
                        use_custom_token=False,
                    )
                )
            assert exc_info.value.status_code == 400
            assert 'expired' in exc_info.value.detail.lower()

    def test_token_handles_credentials_as_dict(self):
        """When credentials is already a dict (not JSON string), parsing succeeds."""
        import asyncio

        code_data = json.dumps(
            {
                'credentials': {
                    'provider': 'google',
                    'id_token': 'dict-tok',
                    'access_token': 'dict-at',
                    'provider_id': 'google.com',
                },
                'redirect_uri': 'omi://auth/callback',
                'code_challenge': _PKCE_CHALLENGE,
                'code_challenge_method': 'S256',
            }
        )
        request = MagicMock()

        with patch('routers.auth.consume_auth_code', return_value=code_data):
            result = asyncio.get_event_loop().run_until_complete(
                auth_token(
                    request=request,
                    grant_type='authorization_code',
                    code='c',
                    redirect_uri='omi://auth/callback',
                    use_custom_token=False,
                    code_verifier=_PKCE_VERIFIER,
                )
            )
            assert result['provider'] == 'google'
            assert result['id_token'] == 'dict-tok'

    def test_token_fails_when_custom_token_generation_fails(self):
        """Custom-token flows must fail clearly instead of returning 200 without custom_token."""
        import asyncio

        code_data = json.dumps(
            {
                'credentials': json.dumps(
                    {
                        'provider': 'apple',
                        'id_token': 'fake-id-token',
                        'access_token': 'fake-access-token',
                        'provider_id': 'apple.com',
                    }
                ),
                'redirect_uri': 'omi://auth/callback',
                'code_challenge': _PKCE_CHALLENGE,
                'code_challenge_method': 'S256',
                'provider': 'apple',
                'auth_flow_id': 'flow-123',
                'created_at': 1000,
            }
        )
        request = MagicMock()

        with patch('routers.auth.consume_auth_code', return_value=code_data), patch(
            'routers.auth._generate_custom_token', new_callable=AsyncMock, side_effect=RuntimeError("firebase down")
        ):
            with pytest.raises(HTTPException) as exc_info:
                asyncio.get_event_loop().run_until_complete(
                    auth_token(
                        request=request,
                        grant_type='authorization_code',
                        code='c',
                        redirect_uri='omi://auth/callback',
                        use_custom_token=True,
                        code_verifier=_PKCE_VERIFIER,
                    )
                )
            assert exc_info.value.status_code == 502
            assert 'authentication token' in exc_info.value.detail

    def test_token_rejects_unsupported_grant_type(self):
        """Non-authorization_code grant type returns 400."""
        import asyncio

        request = MagicMock()
        with pytest.raises(HTTPException) as exc_info:
            asyncio.get_event_loop().run_until_complete(
                auth_token(
                    request=request,
                    grant_type='client_credentials',
                    code='c',
                    redirect_uri='omi://auth/callback',
                    use_custom_token=False,
                )
            )
        assert exc_info.value.status_code == 400
