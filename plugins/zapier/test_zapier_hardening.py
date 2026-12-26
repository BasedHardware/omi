"""Offline regression tests for the Zapier routes and integration clients."""

from __future__ import annotations

import os
import re

import jwt
import sys
import types
import unittest
from contextlib import chdir
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

_plugins_dir = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_plugins_dir), str(_plugins_dir / "omi-plugin-sdk" / "src"), str(_plugins_dir.parent)]

from backend.testing.plugin_transport_test_keys import K1, K2, config_for
from backend.utils.plugin_transport import PluginTransport, opaque_connection_token
from plugin_transport_wire import nonce_key, nonce_ttl

# Exercise the real Redis accessors with an offline client. Pin the legacy
# credential path so no test can reach a real Firestore through ambient ADC;
# plugins/test_db_credential_store.py covers the dual and firestore modes.
os.environ['PLUGIN_CREDENTIAL_STORE'] = 'redis'
with patch('redis.Redis'):
    import db as plugin_db
    from zapier import conversation_created, security

from zapier.client import (
    ZapierClient,
    OmiClient,
    ZapierDatabasePropertyModel,
    ZapierDatabaseModel,
    ZapierOAuthModel,
)
from zapier.conversation_created import _build_zapier_conversation_payload
from zapier.models import ZapierCreateConversation, ZapierSubcribeModel


class FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "{}", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json_data = json_data if json_data is not None else {}

    def json(self):
        if isinstance(self._json_data, Exception):
            raise self._json_data
        return self._json_data


class ZapierClientHardeningTests(unittest.TestCase):
    def test_send_hook_timeout_parameter(self):
        zc = ZapierClient(timeout=7.5)
        conv = ZapierCreateConversation(
            icon={"type": "emoji", "emoji": "🧠"},
            title="Test Conversation",
            speakers=1,
            category="other",
            duration=60,
            overview="Test overview",
            transcript="User: Hello",
        )

        with patch("requests.post") as mock_post:
            mock_post.return_value = FakeResponse(status_code=200, text="{}")
            res = zc.send_hook_conversation_created("https://hooks.zapier.com/hook/123", conv)
            self.assertEqual(res, {"result": "{}"})
            mock_post.assert_called_once()
            _, kwargs = mock_post.call_args
            self.assertEqual(kwargs.get("timeout"), 7.5)

    def test_send_hook_201_and_204_treated_as_success(self):
        zc = ZapierClient()
        conv = ZapierCreateConversation(
            icon={"type": "emoji", "emoji": "🧠"},
            title="Test",
            speakers=1,
            category="other",
            duration=10,
            overview="Test",
            transcript="Test",
        )

        with patch("requests.post") as mock_post:
            # HTTP 201 Created from webhook
            mock_post.return_value = FakeResponse(status_code=201, text='{"status": "success"}')
            res201 = zc.send_hook_conversation_created("https://hooks.zapier.com/hook/123", conv)
            self.assertEqual(res201, {"result": "{}"})

            # HTTP 204 No Content
            mock_post.return_value = FakeResponse(status_code=204, text="")
            res204 = zc.send_hook_conversation_created("https://hooks.zapier.com/hook/123", conv)
            self.assertEqual(res204, {"result": "{}"})

    def test_send_hook_timeout_and_error_envelopes(self):
        zc = ZapierClient()
        conv = ZapierCreateConversation(
            icon={"type": "emoji", "emoji": "🧠"},
            title="Test",
            speakers=0,
            category="other",
            duration=0,
            overview="",
            transcript="",
        )

        import requests.exceptions as req_exc

        with patch("requests.post") as mock_post:
            # Timeout
            mock_post.side_effect = req_exc.Timeout("Connection timed out")
            res_timeout = zc.send_hook_conversation_created("https://hooks.zapier.com/hook/123", conv)
            self.assertIn("error", res_timeout)
            self.assertEqual(res_timeout["error"]["message"], "Timeout")

            # HTTP 500
            mock_post.side_effect = None
            mock_post.return_value = FakeResponse(status_code=500, text="Internal Server Error")
            res_500 = zc.send_hook_conversation_created("https://hooks.zapier.com/hook/123", conv)
            self.assertIn("error", res_500)
            self.assertEqual(res_500["error"]["status"], 500)


class OmiClientHardeningTests(unittest.TestCase):
    def test_exchanges_setup_grant_with_backend_without_following_redirects(self):
        client = OmiClient(base_url='https://omi.example.test', zapier_app_id='synthetic-app', timeout=5.0)
        with patch('requests.post', return_value=FakeResponse(json_data={'token': 'connection-token'})) as post:
            self.assertEqual(client.issue_zapier_connection('setup-grant'), 'connection-token')
        post.assert_called_once_with(
            'https://omi.example.test/v1/apps/synthetic-app/zapier-connection',
            headers={'Authorization': 'Bearer setup-grant'},
            timeout=5.0,
            allow_redirects=False,
        )

    def test_create_conversation_timeout_and_201_success(self):
        oc = OmiClient(base_url="https://omi.example.test", zapier_app_id="app_123", zapier_app_sk="sk_abc", timeout=5.0)

        class DummyPayload:
            def model_dump(self, mode="json"):
                return {"text": "hello"}

        with patch("requests.post") as mock_post:
            mock_post.return_value = FakeResponse(status_code=201, text='{"id": "conv_1"}')
            res = oc.create_conversation(DummyPayload(), "uid_test")
            self.assertEqual(res, {"result": "{}"})
            _, kwargs = mock_post.call_args
            self.assertEqual(kwargs.get("timeout"), 5.0)

    def test_get_latest_conversation_list_and_dict_handling(self):
        oc = OmiClient(base_url="https://omi.example.test", zapier_app_id="app_123", zapier_app_sk="sk_abc")

        fields = {"created_at": "2026-09-16T10:00:00Z", "structured": {"title": "Test"}}

        with patch("requests.get") as mock_get:
            # 1. Bare list of conversations
            mock_get.return_value = FakeResponse(status_code=200, json_data=[{"id": "c1", **fields}])
            res1 = oc.get_latest_conversation("uid_1")
            self.assertIsNotNone(res1.get("result"))
            self.assertEqual(res1["result"].id, "c1")

            # 2. Wrapped dictionary with "conversations" key
            mock_get.return_value = FakeResponse(status_code=200, json_data={"conversations": [{"id": "c2", **fields}]})
            res2 = oc.get_latest_conversation("uid_1")
            self.assertIsNotNone(res2.get("result"))
            self.assertEqual(res2["result"].id, "c2")

            # 3. Direct single conversation dictionary
            mock_get.return_value = FakeResponse(status_code=200, json_data={"id": "c3", **fields})
            res3 = oc.get_latest_conversation("uid_1")
            self.assertIsNotNone(res3.get("result"))
            self.assertEqual(res3["result"].id, "c3")

            # 4. Empty list returns None result
            mock_get.return_value = FakeResponse(status_code=200, json_data=[])
            res4 = oc.get_latest_conversation("uid_1")
            self.assertEqual(res4, {"result": None})

            # 5. Invalid JSON returns None result without crashing
            mock_get.return_value = FakeResponse(status_code=200, json_data=ValueError("Malformed JSON"))
            res5 = oc.get_latest_conversation("uid_1")
            self.assertEqual(res5, {"result": None})


class ZapierModelsHardeningTests(unittest.TestCase):
    def test_database_property_model_defensive(self):
        # Malformed input
        p1 = ZapierDatabasePropertyModel.from_dict(None)
        self.assertEqual(p1.id, "")

        p2 = ZapierDatabasePropertyModel.from_dict("invalid")
        self.assertEqual(p2.id, "")

        # Valid input with missing keys
        p3 = ZapierDatabasePropertyModel.from_dict({"id": "prop_1"})
        self.assertEqual(p3.id, "prop_1")
        self.assertEqual(p3.name, "")
        self.assertEqual(p3.property_type, "")

    def test_database_model_defensive_and_multi(self):
        # from_dict with None properties
        m1 = ZapierDatabaseModel.from_dict({"id": "db_1", "properties": None})
        self.assertEqual(m1.id, "db_1")
        self.assertEqual(m1.properties, [])

        # from_dict with dict properties
        m2 = ZapierDatabaseModel.from_dict({
            "id": "db_2",
            "properties": {"p1": {"id": "1", "name": "Name", "type": "title"}}
        })
        self.assertEqual(len(m2.properties), 1)
        self.assertEqual(m2.properties[0].id, "1")

        # multi_from_dict with list of dicts
        multi1 = ZapierDatabaseModel.multi_from_dict([{"id": "d1"}, {"id": "d2"}])
        self.assertEqual(len(multi1), 2)
        self.assertEqual(multi1[0].id, "d1")

        # multi_from_dict with single dict (doesn't iterate over keys)
        multi2 = ZapierDatabaseModel.multi_from_dict({"id": "d3"})
        self.assertEqual(len(multi2), 1)
        self.assertEqual(multi2[0].id, "d3")

    def test_oauth_model_defensive(self):
        o1 = ZapierOAuthModel.from_dict(None)
        self.assertEqual(o1.access_token, "")

        o2 = ZapierOAuthModel.from_dict({"access_token": "tok_xyz"})
        self.assertEqual(o2.access_token, "tok_xyz")


class ConversationPayloadHardeningTests(unittest.TestCase):
    def test_payload_builder_null_structured(self):
        # Conversation with structured = None
        conv = types.SimpleNamespace(
            structured=None,
            transcript_segments=[],
            started_at=None,
            finished_at=None,
            get_transcript=lambda: "Hello transcript",
        )

        payload = _build_zapier_conversation_payload(conv)
        self.assertEqual(payload.title, "Omi Conversation")
        self.assertEqual(payload.icon["emoji"], "🧠")
        self.assertEqual(payload.category, "other")
        self.assertEqual(payload.speakers, 0)
        self.assertEqual(payload.duration, 0)
        self.assertEqual(payload.overview, "")
        self.assertEqual(payload.transcript, "Hello transcript")

    def test_payload_builder_emoji_unicode_safety(self):
        # Emoji as str with latin1 encoding quirk
        structured = types.SimpleNamespace(
            emoji="🤖",
            title="Bot Meeting",
            category="work",
            overview="Tech discussion",
        )
        conv = types.SimpleNamespace(
            structured=structured,
            transcript_segments=[types.SimpleNamespace(speaker="SPEAKER_00")],
            started_at=datetime(2026, 9, 16, 10, 0, tzinfo=timezone.utc),
            finished_at=datetime(2026, 9, 16, 10, 15, tzinfo=timezone.utc),
            get_transcript=lambda: "Meeting notes",
        )

        payload = _build_zapier_conversation_payload(conv)
        self.assertEqual(payload.title, "Bot Meeting")
        self.assertEqual(payload.icon["emoji"], "🤖")
        self.assertEqual(payload.speakers, 1)
        self.assertEqual(payload.duration, 900)

    def test_payload_builder_speakers_dedup_and_none_safety(self):
        structured = types.SimpleNamespace(title="Multi-speaker", emoji="🧠", category="social", overview="")
        conv = types.SimpleNamespace(
            structured=structured,
            transcript_segments=[
                types.SimpleNamespace(speaker="SPEAKER_01"),
                types.SimpleNamespace(speaker="SPEAKER_02"),
                types.SimpleNamespace(speaker="SPEAKER_01"),  # duplicate
                {"speaker": "SPEAKER_03"},                    # dict representation
                None,                                         # null segment guard
            ],
            started_at=None,
            finished_at=None,
        )

        payload = _build_zapier_conversation_payload(conv)
        self.assertEqual(payload.speakers, 3)

    def test_payload_builder_duration_clamping(self):
        structured = types.SimpleNamespace(title="Skewed dates", emoji="🧠", category="other", overview="")
        # finished_at is earlier than started_at (clock skew)
        conv = types.SimpleNamespace(
            structured=structured,
            transcript_segments=[],
            started_at=datetime(2026, 9, 16, 12, 0, tzinfo=timezone.utc),
            finished_at=datetime(2026, 9, 16, 11, 0, tzinfo=timezone.utc),
        )

        payload = _build_zapier_conversation_payload(conv)
        self.assertEqual(payload.duration, 0)  # Clamped to 0, not negative

    def test_create_zapier_conversation_str_and_bytes_subscribers(self):
        conv = types.SimpleNamespace(
            structured=types.SimpleNamespace(title="Test", emoji="🧠", category="other", overview=""),
            transcript_segments=[],
            started_at=None,
            finished_at=None,
            get_transcript=lambda: "Test",
        )

        with patch.object(conversation_created, "get_zapier_subscribes") as mock_subs, \
             patch.object(conversation_created, "get_zapier") as mock_gz:
            mock_client = MagicMock()
            mock_client.send_hook_conversation_created.return_value = {"result": "{}"}
            mock_gz.return_value = mock_client

            # Mix of bytes and str subscriber URLs
            mock_subs.return_value = [
                b"https://hooks.zapier.com/bytes_hook",
                "https://hooks.zapier.com/str_hook",
                "",  # empty should be skipped
            ]

            success = conversation_created.create_zapier_conversation("user_123", conv)
            self.assertTrue(success)
            self.assertEqual(mock_client.send_hook_conversation_created.call_count, 2)


    def test_a_failed_hook_is_tried_again_alone(self):
        conv = types.SimpleNamespace(structured=None, transcript_segments=[], started_at=None, finished_at=None)
        hooks = ["https://hooks.zapier.com/ok", "https://hooks.zapier.com/failing"]
        delivered = set()
        sent = []

        def deliver(answer, key="key-1"):
            def send(url, _data):
                sent.append(url)
                return answer if url.endswith("failing") else {"result": "{}"}

            sent.clear()
            with patch.object(conversation_created, "get_zapier_user_status", return_value="enabled"), \
                 patch.object(conversation_created, "get_zapier_subscribes", return_value=hooks), \
                 patch.object(conversation_created, "is_zapier_hook_delivered", side_effect=lambda *a: a in delivered), \
                 patch.object(conversation_created, "mark_zapier_hook_delivered", side_effect=lambda *a: delivered.add(a)), \
                 patch.object(conversation_created, "remove_zapier_subscribes") as remove, \
                 patch.object(conversation_created, "get_zapier") as zapier:
                zapier.return_value.send_hook_conversation_created.side_effect = send
                try:
                    status = 200 if conversation_created.zapier_conversations(conv, "u1", key) == {} else None
                except HTTPException as error:
                    status = error.status_code
            return status, remove

        for error in ({"message": "Timeout"}, {"status": 429, "message": ""}, {"status": 502, "message": ""}):
            self.assertEqual(deliver({"error": error})[0], 503)
        self.assertEqual(sent, hooks[1:])  # the healthy hook got it once, on the first delivery

        status, remove = deliver({"error": {"status": 404, "message": ""}}, "key-2")
        self.assertEqual(status, 200)
        remove.assert_not_called()
        deliver({"error": {"status": 404, "message": ""}}, "key-2")
        self.assertEqual(sent, [])  # a final refusal is not repeated when another hook causes a retry

        status, remove = deliver({"error": {"status": 410, "message": ""}}, "key-3")
        self.assertEqual(status, 200)
        remove.assert_called_once_with("u1", hooks[1])

        self.assertEqual(deliver({"result": "{}"})[0], 200)
        deliver({"result": "{}"})
        self.assertEqual(sent, [])

    def test_subscribe_trigger_validation(self):
        import asyncio

        async def run():
            # Invalid URL scheme
            with self.assertRaises(HTTPException) as ctx:
                await conversation_created.subscribe_zapier_trigger(
                    ZapierSubcribeModel(target_url="ftp://invalid.com"), "u1"
                )
            self.assertEqual(ctx.exception.status_code, 400)

            # Valid URL with enabled user
            with patch.object(conversation_created, "get_zapier_user_status", return_value="enabled"), \
                 patch.object(conversation_created, "store_zapier_subscribes") as mock_store:
                res = await conversation_created.subscribe_zapier_trigger(
                    ZapierSubcribeModel(target_url="https://hooks.zapier.com/valid"), "u1"
                )
                self.assertEqual(res, {})
                mock_store.assert_called_once_with("u1", "https://hooks.zapier.com/valid")

        asyncio.run(run())

    def test_sample_endpoint_extraction_and_fallback(self):
        import asyncio

        async def run():
            # 1. When Omi returns valid conversation
            mock_conv = types.SimpleNamespace(
                structured=types.SimpleNamespace(title="Meeting", emoji="🚀", category="work", overview="Sync"),
                transcript_segments=[types.SimpleNamespace(speaker="Alice")],
                started_at=datetime(2026, 9, 16, 10, 0, tzinfo=timezone.utc),
                finished_at=datetime(2026, 9, 16, 10, 10, tzinfo=timezone.utc),
                get_transcript=lambda: "Alice: Hi",
            )
            with patch.object(conversation_created, "get_omi") as mock_omi:
                mock_client = MagicMock()
                mock_client.get_latest_conversation.return_value = {"result": mock_conv}
                mock_omi.return_value = mock_client

                samples = await conversation_created.get_trigger_conversation_sample("u1")
                self.assertEqual(len(samples), 1)
                self.assertEqual(samples[0].title, "Meeting")
                self.assertEqual(samples[0].icon["emoji"], "🚀")

            # 2. When Omi returns error
            with patch.object(conversation_created, "get_omi") as mock_omi:
                mock_client = MagicMock()
                mock_client.get_latest_conversation.return_value = {"error": {"status": 404}}
                mock_omi.return_value = mock_client

                with self.assertRaises(HTTPException) as ctx:
                    await conversation_created.get_trigger_conversation_sample("u1")
                self.assertEqual(ctx.exception.status_code, 404)

        asyncio.run(run())

    def test_zapier_action_conversations_error_mapping(self):
        action = types.SimpleNamespace(
            text="Take notes",
            source="other_text",
            started_at=None,
            finished_at=None,
            language="en",
            geolocation=None,
        )

        # 1. Success path
        with patch.object(conversation_created, "get_omi") as mock_omi:
            mock_client = MagicMock()
            mock_client.create_conversation.return_value = {"result": "{}"}
            mock_omi.return_value = mock_client

            resp = conversation_created.zapier_action_conversations(action, "u1")
            self.assertEqual(resp.message, "Your memories are synced with Omi.")

        # 2. Error status mapping
        with patch.object(conversation_created, "get_omi") as mock_omi:
            mock_client = MagicMock()
            mock_client.create_conversation.return_value = {"error": {"status": "403"}}
            mock_omi.return_value = mock_client

            with self.assertRaises(HTTPException) as ctx:
                conversation_created.zapier_action_conversations(action, "u1")
            self.assertEqual(ctx.exception.status_code, 403)

    def test_zapier_conversations_disabled_status_guard(self):
        conv = types.SimpleNamespace()
        with patch.object(conversation_created, "get_zapier_user_status", return_value="disabled"), \
             patch.object(conversation_created, "create_zapier_conversation") as mock_create:
            res = conversation_created.zapier_conversations(conv, "u1")
            self.assertEqual(res, {})
            mock_create.assert_not_called()

    def test_type_annotations_evaluate_cleanly_on_all_runtimes(self):
        """Verify type annotations in conversation_created resolve without NameError on all Python versions."""
        import typing
        hints = typing.get_type_hints(_build_zapier_conversation_payload)
        self.assertIn("conversation", hints)
        self.assertIn("return", hints)


class ZapierTransportTests(unittest.TestCase):
    uid = 'test-account'
    transport = PluginTransport('test-zapier-app', 'https://zapier.example.test')
    setup_path = '/setup-zapier'
    status_path = '/setup/zapier'
    delivery_path = '/zapier/memories'
    conversation = {
        'id': 'test-conversation',
        'created_at': '2026-09-16T10:00:00Z',
        'structured': {'title': 'Test ☕'},
        '_omi_backup_audio_token': 'synthetic-claim',
    }

    def setUp(self):
        env = patch.dict(
            os.environ,
            OMI_ZAPIER_APP_ID=self.transport.app_id,
            **config_for(),
        )
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('OMI_ZAPIER_AUTH_MODE', None)
        os.environ.pop('OMI_PLUGIN_APP_ID', None)

        records = {f'zapier_user_status:{self.uid}': b'enabled'}
        self.records = records
        mock_redis = MagicMock()
        for module in (plugin_db, security):
            redis_patch = patch.object(module, 'r', mock_redis)
            redis_patch.start()
            self.addCleanup(redis_patch.stop)
        mock_redis.get.side_effect = records.get
        mock_redis.mget.side_effect = lambda *keys: [records.get(key) for key in keys]

        def insert(key, value, *, nx, ex):
            self.assertTrue(nx)
            self.assertGreater(ex, 0)
            if key in records:
                return None
            records[key] = value.encode()
            return True

        mock_redis.set.side_effect = insert
        transaction = mock_redis.pipeline.return_value.__enter__.return_value
        transaction.mget.side_effect = mock_redis.mget.side_effect
        transaction.mset.side_effect = lambda values: records.update({key: value.encode() for key, value in values.items()})

        app = FastAPI()
        app.include_router(conversation_created.router)
        template_dir = _plugins_dir / 'templates'
        templates = patch.object(
            conversation_created, 'templates', conversation_created.Jinja2Templates(directory=template_dir)
        )
        templates.start()
        self.addCleanup(templates.stop)

        self.http = TestClient(app, base_url=self.transport.base_url)
        self.addCleanup(self.http.close)

    def test_backend_launch_urls_and_forms(self):
        response = self.http.get(self.transport.setup_url(self.transport.base_url + self.setup_path, self.uid))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')
        self.assertIn('name="omi_token"', response.text)
        self.assertIn('Generate integration token', response.text)
        self.assertNotIn('<label>Integration Token', response.text)

        status = self.http.get(self.transport.setup_url(self.transport.base_url + self.status_path, self.uid, 'status'))
        self.assertEqual(status.json(), {'is_setup_completed': True})

        token = self.connect()
        self.assertEqual(plugin_db.get_zapier_user_status(self.uid), 'enabled')
        self.assertEqual(plugin_db.get_zapier_connection(self.uid), (b'enabled', security.connection_digest(token).encode()))
        self.assertNotIn(token.encode(), self.records.values())

    def test_shared_plugins_health_routes(self):
        with (
            chdir(_plugins_dir),
            patch.dict(os.environ, OPENAI_API_KEY='test-key', HEY_OMI_APP_ID='test-notifications-app'),
            patch.dict(sys.modules, {'langchain_groq': types.SimpleNamespace(ChatGroq=MagicMock())}),
            patch('dotenv.load_dotenv'),
        ):
            from plugins.main import app

            with TestClient(app) as client:
                probe = client.get('/zapier/health')
                self.assertEqual(probe.status_code, 200)
                self.assertEqual(probe.json(), {})

                with patch.dict(os.environ, OMI_ZAPIER_AUTH_MODE='enforce', OMI_PLUGIN_VERIFY_KEYS=''):
                    self.assertEqual(client.get('/zapier/health').status_code, 503)
                    for path in ('/health', '/notifications/health'):
                        response = client.get(path)
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(
                            response.json(), {'status': 'healthy', 'service': 'notifications', 'configured': True}
                        )

    def test_expired_setup_link_shows_recovery_on_get_and_form_posts(self):
        token = self.expired_token()
        fields = {'uid': self.uid, 'omi_token': token}
        with (
            patch.object(conversation_created, 'get_zapier_user_status') as lookup,
            patch.object(conversation_created, 'store_zapier_connection') as store,
            patch.object(conversation_created, 'get_omi') as omi,
        ):
            for method, path, kwargs in (
                ('GET', self.setup_path, {'params': fields}),
                ('POST', '/zapier/connect', {'data': fields}),
                ('POST', '/zapier/disconnect', {'data': fields}),
            ):
                with self.subTest(method=method, path=path):
                    response = self.http.request(method, path, **kwargs)
                    self.assertEqual(response.status_code, 401)
                    self.assertTrue(response.headers['Content-Type'].startswith('text/html'))
                    self.assertEqual(response.headers['Cache-Control'], 'no-store')
                    self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')
                    self.assertIn('This setup link expired. Open Zapier setup again from the Omi app.', response.text)
                    self.assertNotIn(token, response.text)
                    self.assertNotIn('<form', response.text)
            lookup.assert_not_called()
            store.assert_not_called()
            omi.assert_not_called()

    def launch_token(self, uid=None, scope='setup'):
        launch = self.transport.setup_url(self.transport.base_url + self.setup_path, uid or self.uid, scope)
        return parse_qs(urlsplit(launch).query)['omi_token'][0]

    def expired_token(self):
        claims = self.transport.decode(self.launch_token(), 'setup')
        return jwt.encode(
            {**claims, 'iat': claims['iat'] - 1000, 'exp': claims['iat'] - 400},
            K1, algorithm='EdDSA', headers={'kid': 'k1'},
        )

    def setup_form(self):
        launch = self.transport.setup_url(self.transport.base_url + self.setup_path, self.uid)
        response = self.http.get(launch)
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(self.http.cookies.get(security.CSRF_COOKIE))
        csrf = re.search(r'name="csrf" value="([^"]+)"', response.text).group(1)
        return {'uid': self.uid, 'omi_token': parse_qs(urlsplit(launch).query)['omi_token'][0], 'csrf': csrf}

    def redeem(self, setup):
        """Spend the grant the way the backend does: same key, in the Redis both services share."""
        claims = self.transport.decode(setup, 'setup')
        ttl = nonce_ttl(claims)
        if ttl <= 0 or not security.r.set(nonce_key(claims), '1', nx=True, ex=ttl):
            raise ValueError('synthetic already-used exchange')
        return opaque_connection_token(claims['sub'])

    def connect(self):
        data = self.setup_form()
        with patch.object(conversation_created, 'get_omi') as get_omi:
            issuer = get_omi.return_value.issue_zapier_connection
            issuer.side_effect = self.redeem
            response = self.http.post('/zapier/connect', data=data)
            issuer.assert_called_once_with(data['omi_token'])
        self.assertEqual(response.status_code, 200)
        return re.search(r'<label>Integration Token <input readonly value="([^"]+)"', response.text).group(1)

    def test_api_uses_signed_subject(self):
        token = self.connect()
        url = '/zapier/trigger/subscribe'
        target = 'https://hooks.example.test/zapier'
        params = {'uid': self.uid}
        headers = {'Authorization': f'Bearer {token}'}
        with patch.object(conversation_created, 'store_zapier_subscribes') as store, patch.object(
            conversation_created, 'remove_zapier_subscribes'
        ) as remove:
            for mode in ('transition', 'enforce'):
                with self.subTest(mode=mode), patch.dict(os.environ, OMI_ZAPIER_AUTH_MODE=mode):
                    self.assertEqual(self.http.get('/zapier/me', headers=headers).status_code, 200)
            for method, mutation in [('POST', store), ('DELETE', remove)]:
                response = self.http.request(method, url, params=params, headers=headers, json={'target_url': target})
                self.assertEqual(response.status_code, 200)
                mutation.assert_called_once_with(self.uid, target)

        with patch.object(conversation_created, 'get_omi') as get_omi:
            omi = get_omi.return_value
            omi.get_latest_conversation.return_value = {'result': None}
            omi.create_conversation.return_value = {'result': None}
            sample = self.http.get('/zapier/trigger/memory/sample', params=params, headers=headers)
            self.assertEqual(sample.status_code, 200)
            omi.get_latest_conversation.assert_called_once_with(self.uid)
            action = self.http.post(
                '/zapier/action/memories', params=params, headers=headers, json={'text': 'Test', 'source': 'other_text'}
            )
            self.assertEqual(action.status_code, 200)
            self.assertEqual(omi.create_conversation.call_args.args[1], self.uid)

    def test_invalid_launch_credentials_are_rejected(self):
        for label, token, uid in (
            ('missing', '', self.uid),
            ('expired', self.expired_token(), self.uid),
            ('wrong scope', self.launch_token(scope='status'), self.uid),
            ('wrong subject', self.launch_token('another-test-account'), self.uid),
            ('missing UID hint', self.launch_token(), ''),
            ('wrong audience', replace(self.transport, app_id='another-test-app').token(self.uid, 'setup'), self.uid),
        ):
            with (
                self.subTest(label=label),
                patch.dict(os.environ, OMI_ZAPIER_AUTH_MODE='enforce'),
                patch.object(conversation_created, 'get_zapier_user_status') as lookup,
            ):
                response = self.http.get(self.setup_path, params={'uid': uid, 'omi_token': token})
                self.assertEqual(response.status_code, 401)
                lookup.assert_not_called()

    def test_all_account_routes_refuse_missing_credentials_and_configuration(self):
        endpoints = (
            ('GET', self.setup_path, {}),
            ('GET', self.status_path, {}),
            ('POST', '/zapier/connect', {'data': {'uid': self.uid}}),
            ('POST', '/zapier/disconnect', {'data': {'uid': self.uid}}),
            ('POST', '/zapier/trigger/subscribe', {'json': {'target_url': 'https://hooks.example.test/zapier'}}),
            ('DELETE', '/zapier/trigger/subscribe', {'json': {'target_url': 'https://hooks.example.test/zapier'}}),
            ('GET', '/zapier/me', {}),
            ('GET', '/zapier/trigger/memory/sample', {}),
            ('POST', '/zapier/action/memories', {'json': {'text': 'Test', 'source': 'other_text'}}),
            ('POST', self.delivery_path, {'json': self.conversation}),
        )
        with (
            patch.dict(os.environ, OMI_ZAPIER_AUTH_MODE='enforce'),
            patch.object(conversation_created, 'get_zapier_user_status') as lookup,
            patch.object(conversation_created, 'store_zapier_connection') as store,
            patch.object(conversation_created, 'get_omi') as omi,
        ):
            for method, url, body in endpoints:
                with self.subTest(method=method, url=url):
                    self.assertEqual(self.http.request(method, url, params={'uid': self.uid}, **body).status_code, 401)
                    with patch.dict(os.environ):
                        del os.environ['OMI_PLUGIN_VERIFY_KEYS']
                        response = self.http.request(method, url, params={'uid': self.uid}, **body)
                        self.assertEqual(response.status_code, 503)
            lookup.assert_not_called()
            store.assert_not_called()
            omi.assert_not_called()

    def test_default_transition_keeps_legacy_calls_working_and_counts_them(self):
        with (
            self.assertLogs('zapier.security', level='WARNING') as logs,
            patch.object(conversation_created, 'create_zapier_conversation') as send,
        ):
            params = {'uid': self.uid}
            self.assertEqual(self.http.get('/zapier/me', params=params).status_code, 200)
            self.assertEqual(
                self.http.get('/zapier/me', params=params, headers={'Authorization': 'Bearer legacy-token'}).status_code,
                200,
            )
            self.assertEqual(self.http.get(self.status_path, params=params).status_code, 401)
            self.assertEqual(self.http.post(self.delivery_path, params=params, json=self.conversation).status_code, 401)
            del os.environ['OMI_PLUGIN_VERIFY_KEYS']
            self.assertEqual(self.http.get(self.status_path, params=params).status_code, 503)
            self.assertEqual(self.http.get('/zapier/health').status_code, 503)
            self.assertEqual(self.http.post(self.delivery_path, params=params, json=self.conversation).status_code, 503)
            send.assert_not_called()
            self.assertEqual(self.http.get('/zapier/me', params=params).status_code, 200)
        self.assertEqual([record.getMessage() for record in logs.records], ['zapier_unsigned_request_count=1'] * 3)

    def test_enforce_requires_connection_scope_and_matching_subject(self):
        token = self.connect()
        with patch.dict(os.environ, OMI_ZAPIER_AUTH_MODE='enforce'):
            for uid, credential in (
                ('another-test-account', token),
                (self.uid, self.launch_token()),
            ):
                response = self.http.get('/zapier/me', params={'uid': uid}, headers={'Authorization': f'Bearer {credential}'})
                self.assertEqual(response.status_code, 401)

    def test_disconnect_and_replacement_revoke_the_previous_credential(self):
        token = self.connect()
        headers = {'Authorization': f'Bearer {token}'}
        self.assertEqual(self.http.get('/zapier/me', headers=headers).status_code, 200)
        replacement = self.connect()
        self.assertNotEqual(token, replacement)
        self.assertEqual(self.http.get('/zapier/me', headers=headers).status_code, 401)

        headers = {'Authorization': f'Bearer {replacement}'}
        self.assertEqual(self.http.get('/zapier/me', headers=headers).status_code, 200)
        data = self.setup_form()
        with patch.object(conversation_created, 'get_omi') as omi:
            omi.return_value.issue_zapier_connection.side_effect = self.redeem
            self.assertEqual(self.http.post('/zapier/disconnect', data=data).status_code, 200)
        self.assertEqual(plugin_db.get_zapier_user_status(self.uid), 'disabled')
        self.assertEqual(self.http.get('/zapier/me', headers=headers, params={'uid': self.uid}).status_code, 401)
        self.assertEqual(self.http.post('/zapier/connect', data={'uid': self.uid}).status_code, 401)
        self.assertEqual(self.http.get('/zapier/me', params={'uid': self.uid}).status_code, 401)

    def test_form_binding_csrf_and_exchange_are_single_use(self):
        first = self.setup_form()
        second = self.setup_form()
        with patch.object(conversation_created, 'get_omi') as omi:
            issuer = omi.return_value.issue_zapier_connection
            issuer.side_effect = self.redeem
            self.assertEqual(self.http.post('/zapier/connect', data=first).status_code, 401)
            self.assertEqual(self.http.post('/zapier/connect', data={**second, 'csrf': 'wrong'}).status_code, 401)
            issuer.assert_not_called()
            cookie = self.http.cookies.get(security.CSRF_COOKIE)
            self.assertEqual(self.http.post('/zapier/connect', data=second).status_code, 200)
            self.http.cookies.set(security.CSRF_COOKIE, cookie)
            self.assertEqual(self.http.post('/zapier/disconnect', data=second).status_code, 401)
            self.assertEqual(self.http.post('/zapier/connect', data=second).status_code, 503)
            self.http.cookies.clear()
            third = self.setup_form()
            cookie = self.http.cookies.get(security.CSRF_COOKIE)
            self.assertEqual(self.http.post('/zapier/disconnect', data=third).status_code, 200)
            self.http.cookies.set(security.CSRF_COOKIE, cookie)
            self.assertEqual(self.http.post('/zapier/connect', data=third).status_code, 503)
            self.assertEqual(plugin_db.get_zapier_user_status(self.uid), 'disabled')

    def test_disconnect_revokes_locally_even_when_backend_issuer_is_unavailable(self):
        token = self.connect()
        data = self.setup_form()
        with patch.object(conversation_created, 'get_omi') as get_omi:
            get_omi.return_value.issue_zapier_connection.side_effect = ValueError('backend unavailable')
            response = self.http.post('/zapier/disconnect', data=data)
            get_omi.return_value.issue_zapier_connection.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(plugin_db.get_zapier_user_status(self.uid), 'disabled')
        self.assertEqual(self.http.get('/zapier/me', headers={'Authorization': f'Bearer {token}'}).status_code, 401)

    def test_malformed_credentials_never_enter_transition_fallback(self):
        with patch.object(conversation_created, 'get_zapier_user_status') as lookup:
            for authorization in ('Bearer oz2', 'Bearer  oz2.abc.abc', 'Bearer\toz2.bad', 'Basic oz2.bad'):
                with self.subTest(authorization=authorization):
                    response = self.http.get(
                        '/zapier/me', params={'uid': self.uid}, headers={'Authorization': authorization}
                    )
                    self.assertEqual(response.status_code, 401)
            lookup.assert_not_called()

    def test_connection_survives_retiring_its_issuance_key(self):
        credential = self.connect()
        with patch.dict(os.environ, **config_for('k2', K2)):
            response = self.http.get('/zapier/me', headers={'Authorization': 'Bearer ' + credential})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                self.http.get('/zapier/me', headers={'Authorization': 'Bearer ' + credential, 'X-UID': 'other'}).status_code,
                401,
            )

    def test_conflicting_app_ids_fail_closed(self):
        with patch.dict(os.environ, OMI_PLUGIN_APP_ID='other-app'):
            self.assertEqual(self.http.get('/zapier/health').status_code, 503)

    def test_issuer_failure_preserves_the_existing_connection(self):
        token = self.connect()
        data = self.setup_form()
        with patch.object(conversation_created, 'get_omi') as get_omi:
            get_omi.return_value.issue_zapier_connection.side_effect = ValueError('synthetic issuer failure')
            response = self.http.post('/zapier/connect', data=data)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.http.get('/zapier/me', headers={'Authorization': f'Bearer {token}'}).status_code, 200)

    def test_signed_delivery_uses_subject_and_original_json(self):
        headers = self.transport.delivery_headers(self.uid, f'{self.transport.base_url}{self.delivery_path}?uid={self.uid}', self.conversation)
        with (
            patch.dict(os.environ, OMI_ZAPIER_AUTH_MODE='enforce'),
            patch.object(conversation_created, 'create_zapier_conversation') as send,
        ):
            response = self.http.post(self.delivery_path, params={'uid': self.uid}, headers=headers, json=self.conversation)
            self.assertEqual(response.status_code, 200)
            replay = self.http.post(self.delivery_path, params={'uid': self.uid}, headers=headers, json=self.conversation)
            self.assertEqual(replay.status_code, 401)
            send.assert_called_once()
            uid, conversation, _ = send.call_args.args
            self.assertEqual(uid, self.uid)
            self.assertEqual(conversation.id, self.conversation['id'])

    def test_delivery_rejects_invalid_signature_and_request_binding(self):
        url = self.transport.base_url + self.delivery_path
        target = f'{url}?uid={self.uid}'
        valid_headers = self.transport.delivery_headers(self.uid, target, self.conversation)
        claims = self.transport.decode(valid_headers[security.DELIVERY_HEADER], 'delivery')
        wrong_key = {security.DELIVERY_HEADER: jwt.encode(claims, K2, algorithm='EdDSA', headers={'kid': 'k1'})}
        for label, headers, uid, payload in (
            ('blank signature', {'X-Omi-Plugin-Authorization': ''}, self.uid, self.conversation),
            ('wrong key', wrong_key, self.uid, self.conversation),
            ('wrong subject', valid_headers, 'another-test-account', self.conversation),
            ('wrong path', self.transport.delivery_headers(self.uid, url + f'/other?uid={self.uid}', self.conversation), self.uid, self.conversation),
            ('changed JSON', valid_headers, self.uid, {**self.conversation, 'discarded': False}),
        ):
            for mode in ('transition', 'enforce'):
                with (
                    self.subTest(label=label, mode=mode),
                    patch.dict(os.environ, OMI_ZAPIER_AUTH_MODE=mode),
                    patch.object(conversation_created, 'get_zapier_user_status') as lookup,
                ):
                    response = self.http.post(self.delivery_path, params={'uid': uid}, headers=headers, json=payload)
                    self.assertEqual(response.status_code, 401)
                    lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
