"""Regression tests for Notion CRM setup authentication and browser binding.

The setup page must issue an OAuth state only to an authenticated browser
(a signed ``omi_token`` setup grant or an existing same-account session), and
the callback must require the browser-bound state cookie for that same uid
before consuming the state or exchanging an authorization code.

Runs under pure standard library Python with zero external dependencies.
"""

import base64
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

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
    try:
        import redis.exceptions
    except ImportError:
        redis_mod = types.ModuleType("redis")
        redis_mod.exceptions = types.ModuleType("redis.exceptions")
        redis_mod.exceptions.RedisError = type("RedisError", (Exception,), {})
        sys.modules["redis"] = redis_mod
        sys.modules["redis.exceptions"] = redis_mod.exceptions


class _FakeStateStore(types.ModuleType):
    def __init__(self, name):
        super().__init__(name)
        self.records = {}
        self.store_notion_crm_api_key = MagicMock()
        self.store_notion_database_id = MagicMock()
        self.get_notion_crm_api_key = MagicMock(return_value=None)
        self.get_notion_database_id = MagicMock(return_value=None)
        self.r = MagicMock()

    def store_notion_state_token(self, token, signed_record, ttl):
        self.records[token] = {"value": signed_record, "ttl": ttl}

    def consume_notion_state_token(self, token):
        record = self.records.pop(token, None)
        return record["value"] if record else None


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

from fastapi import HTTPException

from oauth import conversation_created
from oauth.client import NotionClient


class _Response:
    def __init__(self, name="setup_notion_crm.html", context=None):
        self.name = name
        self.context = context or {}
        self.cookies = {}

    def __getitem__(self, key):
        if key == "context":
            return self.context
        if key == "template":
            return self.name
        raise KeyError(key)

    def set_cookie(self, name, value, **kwargs):
        self.cookies[name] = value


class _Request:
    def __init__(self, cookies=None):
        self.cookies = cookies or {}


class SetupPageAuthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = sys.modules["db"]
        self.store.records.clear()

    async def test_setup_page_rejects_unauthenticated_uid_without_issuing_state(self):
        """Naming a uid without a signed-in session must not issue state or render OAuth URL."""
        fake_client = MagicMock()
        with patch.object(conversation_created, "page_account", return_value=None), patch.object(
            conversation_created, "get_notion", return_value=fake_client
        ):
            response = await conversation_created.setup_notion_crm(MagicMock(), "victim-uid")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.store.records, {})
        fake_client.oauth_url_and_state.assert_not_called()
        fake_client.get_oauth_url.assert_not_called()

    async def test_setup_page_renders_for_authenticated_session(self):
        response_obj = _Response(context={"oauth_url": "https://notion.example/authorize?state=s1"})
        fake_client = MagicMock()
        fake_client.oauth_url_and_state.return_value = ("https://notion.example/authorize?state=s1", "s1")
        with patch.object(
            conversation_created, "page_account", return_value="uid-abc"
        ), patch.object(conversation_created, "get_notion", return_value=fake_client), patch.object(
            conversation_created.templates, "TemplateResponse", return_value=response_obj
        ), patch.object(
            conversation_created, "start_oauth", side_effect=lambda response, uid, state=None: response
        ), patch.object(
            conversation_created, "start_session", side_effect=lambda response, uid: response
        ):
            response = await conversation_created.setup_notion_crm(MagicMock(), "uid-abc", "grant")

        self.assertIs(response, response_obj)
        fake_client.oauth_url_and_state.assert_called_once_with("uid-abc")


class CallbackBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_callback_without_browser_state_cookie_rejects_before_exchange(self):
        """A callback with no state cookie must not consume state or exchange the code."""
        fake_client = MagicMock()
        fake_client.consume_state_token.return_value = "victim-uid"
        fake_client.get_access_token.return_value = {"error": {"status": 400}}
        with patch.object(conversation_created, "finish_oauth", return_value=None), patch.object(
            conversation_created, "get_notion", return_value=fake_client
        ):
            with self.assertRaises(HTTPException) as ctx:
                await conversation_created.callback_auth_notion_crm(
                    MagicMock(), "state-from-victim", "attacker-code"
                )

        self.assertEqual(ctx.exception.status_code, 400)
        fake_client.consume_state_token.assert_not_called()
        fake_client.get_access_token.assert_not_called()
        conversation_created.store_notion_crm_api_key.assert_not_called()

    async def test_callback_rejects_cookie_uid_mismatch_before_exchange(self):
        fake_client = MagicMock()
        fake_client.consume_state_token.return_value = "victim-uid"
        fake_client.get_access_token.return_value = {"error": {"status": 400}}
        with patch.object(
            conversation_created, "finish_oauth", return_value="attacker-uid"
        ), patch.object(conversation_created, "get_notion", return_value=fake_client):
            with self.assertRaises(HTTPException) as ctx:
                await conversation_created.callback_auth_notion_crm(MagicMock(), "state-1", "attacker-code")

        self.assertEqual(ctx.exception.status_code, 400)
        fake_client.get_access_token.assert_not_called()
        conversation_created.store_notion_crm_api_key.assert_not_called()


class BrowserCookieBindingTests(unittest.TestCase):
    def setUp(self):
        key = base64.urlsafe_b64encode(b"c" * 32).rstrip(b"=").decode()
        patcher = patch.dict(os.environ, OMI_PLUGIN_COOKIE_SECRET=key)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_state_cookie_is_bound_to_uid_and_state(self):
        from oauth import notion_crm_auth

        response = _Response()
        notion_crm_auth.start_oauth(response, "uid-abc", "state-123")
        request = _Request(response.cookies)

        self.assertEqual(notion_crm_auth.finish_oauth(request, "state-123"), "uid-abc")
        self.assertIsNone(notion_crm_auth.finish_oauth(request, "state-other"))
        self.assertIsNone(notion_crm_auth.finish_oauth(_Request(), "state-123"))

    def test_session_cookie_binds_same_account(self):
        from oauth import notion_crm_auth

        response = _Response()
        notion_crm_auth.start_session(response, "uid-abc")
        request = _Request(response.cookies)

        self.assertEqual(notion_crm_auth.session_uid(request), "uid-abc")


if __name__ == "__main__":
    unittest.main()
