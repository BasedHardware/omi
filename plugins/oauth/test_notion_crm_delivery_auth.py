"""Hermetic regression tests for Notion CRM conversation webhook caller binding."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import jwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

_plugins_dir = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_plugins_dir), str(_plugins_dir / 'omi-plugin-sdk' / 'src'), str(_plugins_dir.parent)]

os.environ['PLUGIN_CREDENTIAL_STORE'] = 'redis'
import db as plugin_db  # noqa: E402
from oauth import conversation_created  # noqa: E402

from backend.testing.plugin_transport_test_keys import K2, config_for  # noqa: E402
from backend.utils.plugin_transport import PluginTransport  # noqa: E402
from plugin_transport_wire import DELIVERY_HEADER, nonce_key, nonce_ttl  # noqa: E402


class FakeRedis:
    def __init__(self):
        self.store = {}

    def set(self, key, value, *, nx=False, ex=None):
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True


class NotionCrmDeliveryAuthTests(unittest.TestCase):
    uid = 'test-account'
    other = 'another-test-account'
    transport = PluginTransport('notion-crm-app', 'https://plugins.example.test')
    path = '/notion-crm'
    conversation = {
        'id': 'test-conversation',
        'created_at': '2026-09-16T10:00:00Z',
        'structured': {'title': 'Test'},
    }

    def setUp(self):
        env = patch.dict(
            os.environ,
            OMI_NOTION_CRM_APP_ID=self.transport.app_id,
            **config_for(),
        )
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('OMI_NOTION_CRM_AUTH_MODE', None)

        self.redis = FakeRedis()
        redis_patch = patch.object(plugin_db, 'r', self.redis)
        redis_patch.start()
        self.addCleanup(redis_patch.stop)

        self.api_key = patch.object(conversation_created, 'get_notion_crm_api_key', return_value='notion-key')
        self.database_id = patch.object(conversation_created, 'get_notion_database_id', return_value='database-id')
        self.row = patch.object(conversation_created, 'create_notion_row', return_value=True)
        self.api_key_mock = self.api_key.start()
        self.database_id_mock = self.database_id.start()
        self.row_mock = self.row.start()
        self.addCleanup(self.api_key.stop)
        self.addCleanup(self.database_id.stop)
        self.addCleanup(self.row.stop)

        app = FastAPI()
        app.include_router(conversation_created.router)
        self.http = TestClient(app, base_url=self.transport.base_url)
        self.addCleanup(self.http.close)

    def target(self, uid=None, path=None):
        url = self.transport.base_url + (path or self.path)
        if uid is not None:
            url += f'?uid={uid}'
        return url

    def signed_headers(self, uid=None, payload=None, path=None, query_uid=None):
        uid = uid or self.uid
        payload = payload if payload is not None else self.conversation
        target = self.target(uid if query_uid is None else query_uid, path)
        return self.transport.delivery_headers(uid, target, payload)

    def post(self, *, uid=None, headers=None, payload=None, path=None):
        params = {'uid': self.uid if uid is None else uid} if uid is not False else None
        return self.http.post(
            path or self.path,
            params=params,
            headers=headers,
            json=payload if payload is not None else self.conversation,
        )

    def test_enforce_rejects_unsigned_request_without_reading_credentials_or_writing(self):
        with patch.dict(os.environ, OMI_NOTION_CRM_AUTH_MODE='enforce'):
            response = self.post(uid=self.uid)
        self.assertEqual(response.status_code, 401)
        self.api_key_mock.assert_not_called()
        self.database_id_mock.assert_not_called()
        self.row_mock.assert_not_called()

    def test_signed_delivery_uses_verified_subject_and_consumes_nonce(self):
        headers = self.signed_headers()
        with patch.dict(os.environ, OMI_NOTION_CRM_AUTH_MODE='enforce'):
            response = self.post(uid=self.other, headers=headers)
            self.assertEqual(response.status_code, 401)
            self.row_mock.assert_not_called()

            response = self.post(uid=self.uid, headers=headers)
            self.assertEqual(response.status_code, 200)
        self.api_key_mock.assert_called_once_with(self.uid)
        self.database_id_mock.assert_called_once_with(self.uid)
        self.row_mock.assert_called_once()
        self.assertEqual(self.row_mock.call_args.args[0], 'notion-key')
        self.assertEqual(self.row_mock.call_args.args[1], 'database-id')
        self.assertEqual(self.row_mock.call_args.args[2].id, 'test-conversation')
        claims = self.transport.decode(headers[DELIVERY_HEADER], 'delivery')
        self.assertIn(nonce_key(claims), self.redis.store)
        self.assertGreater(nonce_ttl(claims), 0)

        with patch.dict(os.environ, OMI_NOTION_CRM_AUTH_MODE='enforce'):
            replay = self.post(uid=self.uid, headers=headers)
        self.assertEqual(replay.status_code, 401)
        self.assertEqual(self.row_mock.call_count, 1)

    def test_signed_delivery_binds_body_path_and_account(self):
        valid = self.signed_headers()
        wrong_key = jwt.encode(
            self.transport.decode(valid[DELIVERY_HEADER], 'delivery'),
            K2,
            algorithm='EdDSA',
            headers={'kid': 'k1'},
        )
        cases = (
            ('wrong subject', self.signed_headers(uid=self.other), self.conversation),
            ('wrong path', self.signed_headers(path=self.path + '/other'), self.conversation),
            ('wrong key', {DELIVERY_HEADER: wrong_key}, self.conversation),
            ('changed JSON', valid, {**self.conversation, 'id': 'changed'}),
            ('blank signature', {DELIVERY_HEADER: ''}, self.conversation),
        )
        with patch.dict(os.environ, OMI_NOTION_CRM_AUTH_MODE='enforce'):
            for label, headers, payload in cases:
                with self.subTest(label=label):
                    response = self.post(uid=self.uid, headers=headers, payload=payload)
                    self.assertEqual(response.status_code, 401)
        self.row_mock.assert_not_called()

    def test_transition_keeps_legacy_unsigned_delivery_and_counts_it(self):
        with self.assertLogs('oauth.notion_crm_auth', level='WARNING') as logs:
            response = self.post(uid=self.uid)
        self.assertEqual(response.status_code, 200)
        self.api_key_mock.assert_called_once_with(self.uid)
        self.row_mock.assert_called_once()
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ['notion_crm_unsigned_request_count=1'],
        )

    def test_transition_never_accepts_malformed_or_mismatched_credentials(self):
        valid = self.signed_headers()
        wrong_subject = self.signed_headers(uid=self.other)
        with patch.object(conversation_created, 'get_notion_crm_api_key') as lookup:
            for label, uid, headers in (
                ('malformed', self.uid, {DELIVERY_HEADER: 'not-a-token'}),
                ('wrong subject', self.uid, wrong_subject),
                ('changed body', self.uid, valid),
            ):
                payload = {**self.conversation, 'id': 'changed'} if label == 'changed body' else self.conversation
                with self.subTest(label=label):
                    response = self.post(uid=uid, headers=headers, payload=payload)
                    self.assertEqual(response.status_code, 401)
            lookup.assert_not_called()

    def test_enforce_fails_closed_when_configuration_is_missing(self):
        with patch.dict(os.environ, OMI_NOTION_CRM_AUTH_MODE='enforce'):
            with patch.dict(os.environ, OMI_PLUGIN_VERIFY_KEYS=''):
                self.assertEqual(self.post(uid=self.uid).status_code, 503)
            with patch.dict(os.environ, OMI_NOTION_CRM_APP_ID=''):
                self.assertEqual(self.post(uid=self.uid).status_code, 503)
            with patch.dict(os.environ, OMI_NOTION_CRM_AUTH_MODE='unknown'):
                self.assertEqual(self.post(uid=self.uid).status_code, 503)
        self.row_mock.assert_not_called()

    def test_transition_keeps_legacy_unsigned_delivery_without_notion_app_id(self):
        with patch.dict(os.environ, OMI_NOTION_CRM_APP_ID=''), self.assertLogs(
            'oauth.notion_crm_auth', level='WARNING'
        ) as logs:
            response = self.post(uid=self.uid)
        self.assertEqual(response.status_code, 200)
        self.row_mock.assert_called_once()
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ['notion_crm_unsigned_request_count=1'],
        )

    def test_unsigned_request_without_account_is_rejected_in_transition(self):
        response = self.post(uid=False)
        self.assertEqual(response.status_code, 400)
        self.row_mock.assert_not_called()


if __name__ == '__main__':
    unittest.main()
