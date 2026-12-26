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
- `/setup-notion-crm` renders a Connect URL whose state consumes to the uid;
  forged or replayed states fail the callback with 400 before any token
  exchange.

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
        def __init__(self, content="", status_code=200):
            self.content = content
            self.status_code = status_code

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
        self.store_notion_crm_api_key = MagicMock()
        self.store_notion_database_id = MagicMock()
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

from oauth.client import STATE_TOKEN_TTL_SECONDS, NotionClient
from oauth import conversation_created
from oauth.client import client as notion_client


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
        first = self.client.issue_state_token("uid-abc")
        second = self.client.issue_state_token("uid-abc")
        self.assertNotEqual(first, second)

    def test_state_token_carries_no_uid(self):
        """The state is an opaque token; the uid lives only in the server-side record."""
        uid = "uid-abc-sensitive"
        token = self.client.issue_state_token(uid)
        self.assertNotIn(uid, token)
        self.assertNotIn(":", token)

    def test_issued_state_is_expiry_bound(self):
        """Issued records must carry a TTL so unused states age out of the store."""
        token = self.client.issue_state_token("uid-abc")
        self.assertEqual(self.store.recorded_ttl(token), STATE_TOKEN_TTL_SECONDS)
        self.assertGreater(STATE_TOKEN_TTL_SECONDS, 0)

    def test_record_tampering_is_rejected(self):
        """A record whose payload was altered in the store must not validate."""
        uid = "victim-uid"
        token = self.client.issue_state_token(uid)
        record = self.store.records[token]["value"]
        payload, _, mac = record.rpartition(".")
        forged_payload = payload.replace("victim-uid", "attacker-uid")
        self.store.records[token]["value"] = f"{forged_payload}.{mac}"
        self.assertIsNone(self.client.consume_state_token(token))

    def test_foreign_secret_record_is_rejected(self):
        """A record MAC'd under a different secret must not validate."""
        attacker = make_client(secret="attacker-known-secret")
        token = attacker.issue_state_token("victim-uid")
        self.store.records[token] = self.store.records.pop(token)
        self.assertIsNone(self.client.consume_state_token(token))


class StateConsumptionTests(unittest.TestCase):
    def setUp(self):
        self.client = make_client()
        self.store = sys.modules["db"]
        self.store.records.clear()

    def test_consume_roundtrip_then_single_use(self):
        """First consume returns the bound uid; the state is then spent."""
        token = self.client.issue_state_token("uid-abc")
        self.assertEqual(self.client.consume_state_token(token), "uid-abc")
        self.assertIsNone(self.client.consume_state_token(token))

    def test_legacy_deterministic_state_is_rejected(self):
        """The retired `uid:HMAC(uid)` state must no longer validate, even with the right secret."""
        state = legacy_signed_state(self.client, "victim-uid")
        self.assertIsNone(self.client.consume_state_token(state))

    def test_unknown_state_is_rejected(self):
        import secrets

        self.assertIsNone(self.client.consume_state_token(secrets.token_urlsafe(32)))

    def test_empty_and_missing_state_rejected(self):
        self.assertIsNone(self.client.consume_state_token(""))
        self.assertIsNone(self.client.consume_state_token(None))

    def test_roundtrip_supports_colon_in_uid(self):
        uid = "ns:uid-abc"
        token = self.client.issue_state_token(uid)
        self.assertEqual(self.client.consume_state_token(token), uid)


class RouterFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = sys.modules["db"]
        self.store.records.clear()
        patches = [
            unittest.mock.patch.object(
                conversation_created, "page_account", side_effect=lambda request, uid, omi_token='': uid
            ),
            unittest.mock.patch.object(
                conversation_created, "start_oauth", side_effect=lambda response, uid, state=None: state or "state"
            ),
            unittest.mock.patch.object(
                conversation_created, "start_session", side_effect=lambda response, uid: response
            ),
            unittest.mock.patch.object(
                conversation_created, "finish_oauth", side_effect=lambda request, state: "uid-abc"
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_setup_page_issues_consumable_state(self):
        """The setup page renders a Connect URL whose state consumes to the uid."""
        response = await conversation_created.setup_notion_crm(MagicMock(), "uid-abc")
        oauth_url = response["context"]["oauth_url"]
        self.assertIn("state=", oauth_url)
        state = oauth_url.split("state=")[1]
        self.assertEqual(notion_client.consume_state_token(state), "uid-abc")

    async def test_callback_rejects_forged_state_before_token_exchange(self):
        """A state never issued here -> 400, no code exchange."""
        import secrets

        from fastapi import HTTPException

        with unittest.mock.patch.object(notion_client, "get_access_token") as exchange:
            with self.assertRaises(HTTPException) as ctx:
                await conversation_created.callback_auth_notion_crm(
                    MagicMock(), secrets.token_urlsafe(32), "attacker-code"
                )
        self.assertEqual(ctx.exception.status_code, 400)
        exchange.assert_not_called()

    async def test_callback_rejects_replayed_state(self):
        """The second callback carrying the same state -> 400, no second exchange."""
        from fastapi import HTTPException

        state = notion_client.issue_state_token("uid-abc")
        with unittest.mock.patch.object(
            notion_client, "get_access_token", return_value={"error": {"status": 400}}
        ) as exchange:
            first = await conversation_created.callback_auth_notion_crm(MagicMock(), state, "code-1")
            self.assertIsNotNone(first)
            with self.assertRaises(HTTPException) as ctx:
                await conversation_created.callback_auth_notion_crm(MagicMock(), state, "code-2")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(exchange.call_count, 1)

    async def test_callback_accepts_server_issued_state(self):
        """A freshly issued state passes the gate and reaches the token exchange."""
        state = notion_client.issue_state_token("uid-abc")
        with unittest.mock.patch.object(
            notion_client, "get_access_token", return_value={"error": {"status": 400}}
        ) as exchange:
            result = await conversation_created.callback_auth_notion_crm(MagicMock(), state, "some-code")
        self.assertIsNotNone(result)
        exchange.assert_called_once()

    async def test_error_page_reissues_a_fresh_state(self):
        """After a failed exchange the retry page must carry a new, unspent state."""
        from fastapi import HTTPException

        state = notion_client.issue_state_token("uid-abc")
        with unittest.mock.patch.object(
            notion_client, "get_access_token", return_value={"error": {"status": 400}}
        ):
            page = await conversation_created.callback_auth_notion_crm(MagicMock(), state, "some-code")
        retry_state = page["context"]["oauth_url"].split("state=")[1]
        self.assertNotEqual(retry_state, state)
        self.assertEqual(notion_client.consume_state_token(retry_state), "uid-abc")
        self.assertIsNotNone(page["context"].get("error_message"))

    async def test_refused_credential_store_shows_the_setup_page(self):
        """A store that is down, or refuses an account in deletion, is a retry page and never "connected"."""
        from redis.exceptions import RedisError

        state = notion_client.issue_state_token("uid-abc")
        found = {"result": [types.SimpleNamespace(id="db-1")]}
        with unittest.mock.patch.object(
            notion_client, "get_access_token", return_value={"result": types.SimpleNamespace(access_token="tok")}
        ), unittest.mock.patch.object(
            notion_client, "get_databases_edited_time_desc", return_value=found
        ), unittest.mock.patch.object(
            conversation_created, "validate_database", return_value=True
        ), unittest.mock.patch.object(
            conversation_created, "store_notion_crm_api_key", side_effect=RedisError("refused")
        ):
            page = await conversation_created.callback_auth_notion_crm(MagicMock(), state, "some-code")
        self.assertEqual(page["template"], "setup_notion_crm.html")
        self.assertIn("400006", page["context"]["error_message"])


if __name__ == "__main__":
    unittest.main()
