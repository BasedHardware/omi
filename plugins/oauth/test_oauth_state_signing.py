"""Hermetic regression tests for Notion CRM OAuth state single-use issuance.

Covers the OAuth state class where the callback binds a third-party credential
to an Omi account: a state accepted by the callback must be issued by this
server, bound to one uid, single-use, and expiring — never a value derivable
from the uid alone.

- `issue_state_token` issues a fresh random token per call, stored server-side
  with a TTL; the token itself carries no uid.
- `consume_state_token` consumes the record atomically: the first call returns
  the bound uid; every later call — and any state never issued here (forged,
  tampered, foreign-secret, or the retired deterministic `uid:HMAC(uid)`
  construction) — returns None.
- a state consumes only with the secret of the browser it was issued to.

`test_notion_setup_auth.py` drives the setup, callback and status routes.

The `db` module is stubbed with a dict-backed fake mirroring the Redis
setex/getdel semantics of the real state store.

Runs under pure standard library Python with zero external dependencies.
"""

import os
import sys
import types
import unittest
import unittest.mock
from unittest.mock import MagicMock

_plugins_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _plugins_dir not in sys.path:
    sys.path.insert(0, _plugins_dir)


def _stub_requests():
    if "requests" in sys.modules:
        return
    req = types.ModuleType("requests")
    req_exc = types.ModuleType("requests.exceptions")

    class RequestException(Exception):
        pass

    req_exc.RequestException = RequestException
    req.RequestException = RequestException
    req.exceptions = req_exc
    req.Response = type("Response", (), {})
    req.post = MagicMock()
    req.get = MagicMock()
    utils = types.ModuleType("requests.utils")
    utils.quote = lambda s, safe="": s.replace(":", "%3A")
    req.utils = utils
    sys.modules["requests"] = req
    sys.modules["requests.exceptions"] = req_exc
    sys.modules["requests.utils"] = utils


def _stub_fastapi():
    if "fastapi" in sys.modules:
        return
    fa = types.ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code: int, detail: str = ""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class APIRouter:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, *args, **kwargs):
            return lambda fn: fn

        def post(self, *args, **kwargs):
            return lambda fn: fn

    class Request:
        pass

    fa.HTTPException = HTTPException
    fa.APIRouter = APIRouter
    fa.Request = Request
    sys.modules["fastapi"] = fa

    far = types.ModuleType("fastapi.responses")

    class HTMLResponse:
        pass

    far.HTMLResponse = HTMLResponse
    sys.modules["fastapi.responses"] = far

    fat = types.ModuleType("fastapi.templating")

    class Jinja2Templates:
        def __init__(self, *args, **kwargs):
            pass

        def TemplateResponse(self, name, context):
            return {"template": name, "context": context}

    fat.Jinja2Templates = Jinja2Templates
    sys.modules["fastapi.templating"] = fat


def _stub_redis():
    """The callback names Redis's error class; this suite must also run where the package is missing."""
    try:
        import redis.exceptions
    except ImportError:
        redis_mod = types.ModuleType("redis")
        redis_mod.exceptions = types.ModuleType("redis.exceptions")
        redis_mod.exceptions.RedisError = type("RedisError", (Exception,), {})
        sys.modules["redis"] = redis_mod
        sys.modules["redis.exceptions"] = redis_mod.exceptions


class _FakeStateStore(types.ModuleType):
    """Dict-backed stand-in for the db.py state helpers (Redis setex/getdel semantics)."""

    def __init__(self, name):
        super().__init__(name)
        self.records = {}
        # Credential helpers the router imports via `from db import *`.
        self.store_notion_crm_connection = MagicMock()
        self.get_notion_crm_api_key = MagicMock(return_value=None)
        self.get_notion_database_id = MagicMock(return_value=None)

    def store_notion_state_token(self, token, signed_record, ttl):
        self.records[token] = {"value": signed_record, "ttl": ttl}

    def consume_notion_state_token(self, token):
        record = self.records.pop(token, None)
        return record["value"] if record else None

    def recorded_ttl(self, token):
        return self.records[token]["ttl"]


def _stub_db_and_models():
    if not isinstance(sys.modules.get("db"), _FakeStateStore):
        sys.modules["db"] = _FakeStateStore("db")
    if "models" not in sys.modules:
        models_mod = types.ModuleType("models")
        models_mod.Conversation = MagicMock()
        models_mod.EndpointResponse = MagicMock()
        sys.modules["models"] = models_mod


_stub_requests()
_stub_fastapi()
_stub_redis()
_stub_db_and_models()

import hashlib
import hmac

from oauth.client import NotionClient

BROWSER = "browser-secret"
GRANT = {"nonce": "setup-link", "deadline": 0}
TTL = 600


def make_client(secret="test-secret-123"):
    return NotionClient(
        oauth_client_id="cid",
        oauth_client_secret=secret,
        oauth_redirect_uri="https://example.com/cb",
        auth_url="https://api.notion.com/v1/oauth/authorize?client_id=cid",
    )


def legacy_signed_state(client, uid):
    """The retired construction: deterministic `uid:HMAC(uid)` with no nonce or expiry."""
    sig = hmac.new(
        (client.oauth_client_secret or "").encode("utf-8"),
        uid.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]
    return f"{uid}:{sig}"


class StateIssuanceTests(unittest.TestCase):
    def setUp(self):
        self.client = make_client()
        self.store = sys.modules["db"]
        self.store.records.clear()

    def test_issued_state_is_random_per_issue(self):
        """Two issues for the same uid must never produce the same state."""
        first = self.client.issue_state_token("uid-abc", BROWSER, GRANT, TTL)
        second = self.client.issue_state_token("uid-abc", BROWSER, GRANT, TTL)
        self.assertNotEqual(first, second)

    def test_state_token_carries_no_uid(self):
        """The state is an opaque token; the uid lives only in the server-side record."""
        uid = "uid-abc-sensitive"
        token = self.client.issue_state_token(uid, BROWSER, GRANT, TTL)
        self.assertNotIn(uid, token)
        self.assertNotIn(":", token)

    def test_issued_state_is_expiry_bound(self):
        """Issued records must carry a TTL so unused states age out of the store."""
        token = self.client.issue_state_token("uid-abc", BROWSER, GRANT, TTL)
        self.assertEqual(self.store.recorded_ttl(token), TTL)

    def test_record_tampering_is_rejected(self):
        """A record whose payload was altered in the store must not validate."""
        uid = "victim-uid"
        token = self.client.issue_state_token(uid, BROWSER, GRANT, TTL)
        record = self.store.records[token]["value"]
        payload, _, mac = record.rpartition(".")
        forged_payload = payload.replace("victim-uid", "attacker-uid")
        self.store.records[token]["value"] = f"{forged_payload}.{mac}"
        self.assertIsNone(self.client.consume_state_token(token, BROWSER))

    def test_foreign_secret_record_is_rejected(self):
        """A record MAC'd under a different secret must not validate."""
        attacker = make_client(secret="attacker-known-secret")
        token = attacker.issue_state_token("victim-uid", BROWSER, GRANT, TTL)
        self.store.records[token] = self.store.records.pop(token)
        self.assertIsNone(self.client.consume_state_token(token, BROWSER))


class StateConsumptionTests(unittest.TestCase):
    def setUp(self):
        self.client = make_client()
        self.store = sys.modules["db"]
        self.store.records.clear()

    def test_consume_roundtrip_then_single_use(self):
        """First consume returns the bound uid; the state is then spent."""
        token = self.client.issue_state_token("uid-abc", BROWSER, GRANT, TTL)
        record = self.client.consume_state_token(token, BROWSER)
        self.assertEqual((record["uid"], record["grant"]), ("uid-abc", GRANT))
        self.assertIsNone(self.client.consume_state_token(token, BROWSER))

    def test_state_of_another_browser_is_rejected(self):
        for other in ("other-browser", "", None):
            token = self.client.issue_state_token("uid-abc", BROWSER, GRANT, TTL)
            self.assertIsNone(self.client.consume_state_token(token, other))

    def test_legacy_deterministic_state_is_rejected(self):
        """The retired `uid:HMAC(uid)` state must no longer validate, even with the right secret."""
        state = legacy_signed_state(self.client, "victim-uid")
        self.assertIsNone(self.client.consume_state_token(state, BROWSER))

    def test_unknown_state_is_rejected(self):
        import secrets

        self.assertIsNone(self.client.consume_state_token(secrets.token_urlsafe(32), BROWSER))

    def test_empty_and_missing_state_rejected(self):
        self.assertIsNone(self.client.consume_state_token("", BROWSER))
        self.assertIsNone(self.client.consume_state_token(None, BROWSER))

    def test_roundtrip_supports_colon_in_uid(self):
        uid = "ns:uid-abc"
        token = self.client.issue_state_token(uid, BROWSER, GRANT, TTL)
        self.assertEqual(self.client.consume_state_token(token, BROWSER)["uid"], uid)


if __name__ == "__main__":
    unittest.main()
