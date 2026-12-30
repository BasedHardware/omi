"""Notion CRM setup, callback and status against the backend's real link signer.

Installed apps open the links the backend puts in the app's details, so the normal flow here
starts from those links. Redis and Notion are in-memory fakes.
Run: bash scripts/run-plugin-notion-setup-tests.sh
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import html
import json
import os
import secrets
import sys
import time
import types
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

_plugins_dir = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_plugins_dir), str(_plugins_dir / 'omi-plugin-sdk' / 'src'), str(_plugins_dir.parent)]

from backend.testing.plugin_transport_test_keys import K2, config_for  # noqa: E402
from backend.utils.plugin_transport import PluginTransport, authorize_app_setup, plugin_transport  # noqa: E402

os.environ['PLUGIN_CREDENTIAL_STORE'] = 'redis'
with patch('redis.Redis'), patch.dict(os.environ, OMI_NOTION_CRM_APP_ID='wrong-at-startup', NOTION_OAUTH_CLIENT_SECRET='test-secret'):
    import db as plugin_db  # noqa: E402
    from oauth import conversation_created  # noqa: E402
    from oauth.client import client as notion_client  # noqa: E402

APP_ID = 'notion-crm'
BASE = 'https://plugins.example.test'
SETUP = BASE + '/setup-notion-crm'
STATUS = BASE + '/setup/notion-crm'
UID = 'test-account'
OTHER = 'another-test-account'
FIELDS = ('Title', 'Speakers', 'Category', 'Duration (seconds)', 'Overview')


class FakeRedis:
    def __init__(self):
        self.store = {}
        self.saves_left = None  # how many connection writes succeed before Redis fails; None is all

    def _live(self, key):
        return key in self.store and time.time() < self.store[key][1]

    def _save(self, values):
        if self.saves_left == 0:
            raise RedisError('down')
        if self.saves_left:
            self.saves_left -= 1
        self.store.update({key: (value.encode(), float('inf')) for key, value in values.items()})

    def get(self, key):
        return self.store[key][0] if self._live(key) else None

    def mget(self, *keys):
        return [self.get(key) for key in keys]

    def pipeline(self):
        pipe = MagicMock()
        pipe.__enter__.return_value = pipe

        def execute():
            self._save(*pipe.mset.call_args.args)
            self.delete(*pipe.delete.call_args.args)

        pipe.execute.side_effect = execute
        return pipe

    def set(self, key, value, *, nx=False, ex=None):
        if ex is None:
            return self._save({key: value})
        if nx and self._live(key):
            return None
        self.store[key] = (value, time.time() + ex)
        return True

    def setex(self, key, ttl, value):
        self.store[key] = (value.encode(), time.time() + ttl)

    def delete(self, *keys):
        for key in keys:
            self.store.pop(key, None)

    def getdel(self, key):
        value = self.store[key][0] if self._live(key) else None
        self.store.pop(key, None)
        return value


class OldServer:
    """The state code of the service before the browser check: plugins/db.py and plugins/oauth/client.py
    at main f9e72814312, without docstrings. Its db functions are methods here."""

    oauth_client_secret = notion_client.oauth_client_secret

    def store_notion_state_token(self, state, signed_record, ttl):
        plugin_db.r.setex(f'notion_state_token:{state}', ttl, signed_record)

    def consume_notion_state_token(self, state):
        val = plugin_db.r.getdel(f'notion_state_token:{state}')
        return val.decode('utf-8') if val else None

    def _state_mac(self, payload):
        return hmac.new(
            (self.oauth_client_secret or "").encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def issue_state_token(self, uid, ttl=600):
        token = secrets.token_urlsafe(32)
        record = json.dumps(
            {"uid": uid, "created_at": int(time.time()), "ttl": ttl},
            sort_keys=True,
            separators=(",", ":"),
        )
        self.store_notion_state_token(token, f"{record}.{self._state_mac(record)}", ttl)
        return token

    def consume_state_token(self, state):
        if not state:
            return None
        raw = self.consume_notion_state_token(state)
        if not raw:
            return None
        record_json, sep, mac = raw.rpartition(".")
        if not sep or not record_json:
            return None
        if not hmac.compare_digest(self._state_mac(record_json), mac):
            return None
        try:
            record = json.loads(record_json)
        except ValueError:
            return None
        uid = record.get("uid") if isinstance(record, dict) else None
        return uid if uid else None


class FakeApp(types.SimpleNamespace):
    def model_copy(self, deep):
        return copy.deepcopy(self)


def notion_reply(url, **kwargs):
    if url.endswith('/oauth/token'):
        body = {'access_token': 'token-for-' + kwargs['json']['code']}
    elif url.endswith('/search'):
        body = {'results': [{'id': 'database', 'properties': {}}]}
    else:
        body = {'id': 'database', 'properties': {name: {'name': name} for name in FIELDS}}
    return types.SimpleNamespace(status_code=200, json=lambda: body)


def with_uid(url, uid=UID):
    """What installed apps do to a link before opening it: move the account to the end."""
    parts = urlsplit(url)
    kept = [pair for pair in parts.query.split('&') if pair and not pair.startswith('uid=')]
    return parts._replace(query='&'.join([*kept, f'uid={uid}'])).geturl()


class NotionSetupAuthTests(unittest.TestCase):
    def setUp(self):
        registry = json.dumps({APP_ID: {'base_url': BASE}})
        env = {**config_for(), 'OMI_PLUGIN_TRANSPORT_JSON': registry}
        self.redis = FakeRedis()
        for patcher in (
            patch.dict(os.environ, env),
            patch.object(plugin_db, 'r', self.redis),
            patch.object(notion_client, 'auth_url', 'https://api.notion.com/v1/oauth/authorize?client_id=c'),
            patch('oauth.client.requests.post', side_effect=notion_reply),
            patch('oauth.client.requests.get', side_effect=notion_reply),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        cwd = chdir(_plugins_dir)
        cwd.__enter__()
        self.addCleanup(cwd.__exit__, None, None, None)

    @property
    def saved(self):
        """The connections the service holds, read back through its own store."""
        found = {}
        for uid in (UID, OTHER):
            key, database, _ = plugin_db.get_notion_crm_connection(uid)
            if key or database:
                found[uid] = {'key': key, 'db': database}
        return found

    def connect(self, key='key', database='database'):
        self.redis.store.update(
            {
                f'notion_crm_api_key:{UID}': (key.encode(), float('inf')),
                f'notion_database_id:{UID}': (database.encode(), float('inf')),
            }
        )

    def browser(self):
        app = FastAPI()
        app.include_router(conversation_created.router)
        client = TestClient(app, base_url=BASE)
        self.addCleanup(client.close)
        return client

    def link(self, url=SETUP, uid=UID, scope='setup'):
        return plugin_transport(APP_ID).setup_url(url, uid, scope)

    def clock(self):
        """Hold the time still. Returns a setter for the seconds since the clock started."""
        start = int(time.time())
        patcher = patch('time.time', return_value=start)
        now = patcher.start()
        self.addCleanup(patcher.stop)
        return lambda seconds: setattr(now, 'return_value', start + seconds)

    def assert_expired(self, page):
        self.assertEqual(page.status_code, 401)
        self.assertIn('link expired', page.text)
        self.assertNotIn('Connect with Notion', page.text)

    def state(self, page):
        self.assertEqual(page.status_code, 200, page.text)
        href = page.text.split('<a href="')[1].split('"')[0].replace('&amp;', '&')
        return parse_qs(urlsplit(href).query)['state'][0]

    def finish(self, browser, state, code='code'):
        return browser.get('/auth/notion/callback', params={'state': state, 'code': code})

    # --- A normal setup ---

    def test_installed_app_connects_from_the_links_in_app_details(self):
        stored = FakeApp(
            id=APP_ID,
            external_integration=types.SimpleNamespace(
                auth_steps=[types.SimpleNamespace(url=SETUP)], app_home_url=None, setup_completed_url=STATUS
            ),
        )
        integration = authorize_app_setup(stored, UID).external_integration
        browser, phone = self.browser(), self.browser()
        status_link = with_uid(integration.setup_completed_url)
        self.assertEqual(phone.get(status_link).json(), {'is_setup_completed': False})

        page = browser.get(with_uid(integration.auth_steps[0].url))
        done = self.finish(browser, self.state(page))

        self.assertIn('Notion is connected', done.text)
        self.assertEqual(self.saved, {UID: {'key': 'token-for-code', 'db': 'database'}})
        self.assertEqual(phone.get(status_link).json(), {'is_setup_completed': True})

    def test_browser_cookie_and_private_pages(self):
        browser = self.browser()
        page = browser.get(self.link())
        cookie = page.headers['set-cookie']
        self.assertTrue(cookie.startswith('__Host-omi_notion_setup='))
        for attr in ('HttpOnly', 'Secure', 'SameSite=lax', 'Path=/'):
            self.assertIn(attr, cookie)
        self.assertNotIn('Domain=', cookie)
        for response in (page, self.finish(browser, self.state(page)), browser.get(SETUP)):
            self.assertEqual(response.headers.get('cache-control'), 'no-store')
            self.assertEqual(response.headers.get('referrer-policy'), 'no-referrer')

    def test_setup_opened_twice_in_one_browser_finishes_from_the_first_page(self):
        browser = self.browser()
        first = self.state(browser.get(self.link()))
        second = browser.get(self.link())
        self.assertEqual(second.headers['referrer-policy'], 'no-referrer')
        self.assertEqual(second.headers['cache-control'], 'no-store')
        self.assertIn('Notion is connected', self.finish(browser, first).text)

    def test_retry_after_a_notion_error_still_connects(self):
        browser = self.browser()
        state = self.state(browser.get(self.link()))
        with patch.object(notion_client, 'get_access_token', return_value={'error': {'status': 400}}):
            page = self.finish(browser, state)
        self.assertIn('Something went wrong', page.text)
        self.assertNotEqual(self.state(page), state)
        self.assertIn('Notion is connected', self.finish(browser, self.state(page)).text)

    def test_declining_in_notion_offers_another_try(self):
        browser = self.browser()
        declined = {'state': self.state(browser.get(self.link())), 'error': 'access_denied'}
        page = browser.get('/auth/notion/callback', params=declined)
        self.assertIn("Notion wasn't connected. You can try again.", html.unescape(page.text))
        self.assertEqual(self.saved, {})
        self.assertIn('Notion is connected', self.finish(browser, self.state(page)).text)
        self.assertEqual(browser.get('/auth/notion/callback', params=declined).status_code, 401)

    # --- One link, one deadline ---

    def test_a_second_tab_cannot_replace_the_connection(self):
        at, browser = self.clock(), self.browser()
        link = self.link()
        at(300)
        first, second, third = (self.state(browser.get(link)) for _ in range(3))
        at(320)
        self.assertIn('Notion is connected', self.finish(browser, first).text)
        at(630)
        self.assert_expired(self.finish(browser, second, code='other'))
        for moment in (800, 1300):
            at(moment)
            third = self.state(self.finish(browser, third, code=''))
        at(1799)
        self.assert_expired(self.finish(browser, third, code='other'))
        self.assertEqual(self.saved[UID]['key'], 'token-for-code')

    def retry_until(self, browser, state, at):
        for seconds in (590, 1180, 1770):
            at(seconds)
            state = self.state(self.finish(browser, state, code=''))
        return state

    def test_state_expires_after_ten_minutes(self):
        at, browser = self.clock(), self.browser()
        state = self.state(browser.get(self.link()))
        at(600)
        self.assert_expired(self.finish(browser, state))

    def test_setup_can_finish_until_the_deadline_and_not_after(self):
        at, browser = self.clock(), self.browser()
        link = self.link()
        first, second = (self.state(browser.get(link)) for _ in range(2))
        for seconds in (590, 1180, 1770):
            at(seconds)
            first, second = (self.state(self.finish(browser, s, code='')) for s in (first, second))
        at(1800)
        self.assert_expired(self.finish(browser, first))
        self.assertEqual(self.saved, {})
        at(1799)
        self.assertIn('Notion is connected', self.finish(browser, second).text)

    def test_a_retry_page_does_not_extend_the_deadline(self):
        at, browser = self.clock(), self.browser()
        state = self.state(browser.get(self.link()))
        state = self.retry_until(browser, state, at)
        at(1790)
        with patch.object(notion_client, 'get_access_token', return_value={'error': {'status': 400}}):
            retry = self.state(self.finish(browser, state))
        at(1800)
        self.assert_expired(self.finish(browser, retry))
        self.assertEqual(self.saved, {})

    def test_the_deadline_can_pass_while_notion_answers(self):
        at = self.clock()
        exchange = notion_client.get_access_token
        for answer in (exchange, lambda code: {'error': {'status': 400}}):
            at(0)
            browser = self.browser()
            state = self.state(browser.get(self.link()))
            state = self.retry_until(browser, state, at)
            at(1799)

            def slow(code):
                at(1801)
                return answer(code)

            with patch.object(notion_client, 'get_access_token', side_effect=slow):
                self.assert_expired(self.finish(browser, state))
        self.assertEqual(self.saved, {})

    # --- Setup ---

    def test_setup_needs_a_link_signed_for_this_account(self):
        signed = self.link()
        with patch.dict(os.environ, config_for('k1', K2)):
            foreign = self.link()
        refused = {
            'no proof': f'{SETUP}?uid={UID}',
            'no account': SETUP,
            'another account': signed.replace(f'uid={UID}', f'uid={OTHER}'),
            'status link': self.link(scope='status'),
            'link for another address': self.link(STATUS).replace('/setup/notion-crm', '/setup-notion-crm'),
            'unknown key': foreign,
            'changed query': signed + '&extra=1',
            'duplicate account': signed + f'&uid={UID}',
            'another app': PluginTransport('zapier', BASE).setup_url(SETUP, UID),
        }
        for name, url in refused.items():
            with self.subTest(name):
                page = self.browser().get(url)
                self.assertEqual(page.status_code, 401)
                self.assertNotIn('Connect with Notion', page.text)
        self.assertEqual(self.redis.store, {})

    def test_refusal_says_what_to_do(self):
        old_phone = self.link() + f'?uid={UID}'  # builds before Sep 20 2026
        for url in (f'{SETUP}?uid={UID}', old_phone):
            self.assertIn('update the Omi app', self.browser().get(url).text)
        with patch('time.time', return_value=1):
            expired = self.link()
        self.assertIn('link expired', self.browser().get(expired).text)

    def test_missing_configuration_fails_closed(self):
        urls = (self.link(), self.link(STATUS, scope='status'), f'{STATUS}?uid={UID}')
        with patch.dict(os.environ, OMI_PLUGIN_VERIFY_KEYS=''):
            for url in urls:
                self.assertEqual(self.browser().get(url).status_code, 503)

    def test_a_missing_or_wrong_app_id_setting_changes_nothing(self):
        for value in ('', 'notion'):
            with self.subTest(value), patch.dict(os.environ, OMI_NOTION_CRM_APP_ID=value):
                self.state(self.browser().get(self.link()))
                answer = self.browser().get(self.link(STATUS, scope='status'))
                self.assertEqual(answer.json(), {'is_setup_completed': False})

    # --- Callback ---

    def test_callback_belongs_to_the_browser_that_started(self):
        original = self.browser()
        state = self.state(original.get(self.link()))
        never_started, own_setup = self.browser(), self.browser()
        own_setup.get(self.link(uid=OTHER))
        for browser in (never_started, own_setup):
            with patch.object(notion_client, 'get_access_token') as exchange:
                page = self.finish(browser, state)
                self.assertEqual(page.status_code, 401)
                exchange.assert_not_called()
        self.assertEqual(self.saved, {})
        self.assertIn('Notion is connected', self.finish(original, state).text)

    def test_first_open_binds_link_before_exchange(self):
        link, browser = self.link(), self.browser()
        self.state(browser.get(link))
        self.assert_expired(self.browser().get(link))
        self.state(browser.get(link))

    def test_previous_setup_must_reopen_with_fresh_link(self):
        with patch.object(self.redis, 'get', return_value=b'1'), patch.object(self.redis, 'set', return_value=None):
            self.assert_expired(self.browser().get(self.link()))
        self.state(self.browser().get(self.link()))

    def test_missing_client_secret_refuses_setup(self):
        with patch.object(notion_client, 'oauth_client_secret', None):
            self.assertEqual(self.browser().get(self.link()).status_code, 503)
        self.assertEqual(self.redis.store, {})

    def test_nonce_store_unavailable_refuses_the_write(self):
        browser = self.browser()
        state = self.state(browser.get(self.link()))
        with patch.object(self.redis, 'set', side_effect=RedisError('down')):
            self.assertEqual(self.finish(browser, state).status_code, 503)
        self.assertEqual(self.saved, {})

    def test_callback_rejects_forged_and_replayed_states_before_the_exchange(self):
        browser = self.browser()
        state = self.state(browser.get(self.link()))
        self.finish(browser, state)
        with patch.object(notion_client, 'get_access_token') as exchange:
            for bad in (state, 'never-issued'):
                self.assertEqual(self.finish(browser, bad).status_code, 401)
        exchange.assert_not_called()

    def test_a_used_setup_link_cannot_replace_the_connection(self):
        link = self.link()
        browser, replay = self.browser(), self.browser()
        self.finish(browser, self.state(browser.get(link)))
        self.assert_expired(replay.get(link))
        self.assert_expired(self.finish(browser, self.state(browser.get(link)), code='other'))
        self.assertEqual(self.saved[UID]['key'], 'token-for-code')

    def test_old_and_new_servers_refuse_each_others_states(self):
        old, browser = OldServer(), self.browser()
        new_state = self.state(browser.get(self.link()))
        self.assertIsNone(old.consume_state_token(new_state))
        self.assertIn('Notion is connected', self.finish(browser, new_state).text)

        old_state = old.issue_state_token(UID)
        self.assert_expired(self.finish(browser, old_state, code='other'))
        self.assertEqual(self.saved[UID]['key'], 'token-for-code')
        self.assertEqual(old.consume_state_token(old_state), UID)  # not used up by the new server

    def test_a_reconnect_that_fails_never_mixes_two_connections(self):
        old, new = {'key': 'old-key', 'db': 'old-database'}, {'key': 'token-for-code', 'db': 'database'}
        for saves, expected in ((0, old), (1, new)):
            with self.subTest(saves=saves):
                self.connect('old-key', 'old-database')
                browser = self.browser()
                state = self.state(browser.get(self.link()))
                self.redis.saves_left = saves
                page = self.finish(browser, state)
                self.assertIn('Notion is connected' if saves else '400006', page.text)
                self.assertEqual(self.saved[UID], expected)

    # --- Status ---

    def test_unproven_status_never_depends_on_the_account(self):
        self.connect()
        for uid in (UID, OTHER):
            for url in (f'{STATUS}?uid={uid}', self.link(uid=uid), self.link(STATUS, uid, 'status') + f'?uid={uid}'):
                query = urlsplit(url).query
                answer = self.browser().get(f'{STATUS}?{query}')
                self.assertEqual((answer.status_code, answer.json()), (200, {'is_setup_completed': True}))

    def test_unproven_status_never_reads_storage(self):
        wrong_account = with_uid(self.link(STATUS, uid=OTHER, scope='status'))
        with patch.object(conversation_created, 'get_notion_crm_connection') as read:
            for url in (wrong_account, f'{STATUS}?uid={UID}', self.link(STATUS, scope='setup')):
                self.assertEqual(self.browser().get(url).json(), {'is_setup_completed': True})
            read.assert_not_called()

    def test_status_is_unavailable_when_the_backend_signs_with_a_key_we_lack(self):
        for kid in ('k2', 'k1'):  # a new key, and other key material under a known name
            with self.subTest(kid):
                with patch.dict(os.environ, config_for(kid, K2)):
                    probe = self.link(STATUS, scope='status')
                    with patch('time.time', return_value=1):
                        expired = self.link(STATUS, scope='status')
                self.assertEqual(self.browser().get(probe).status_code, 503)
                for harmless in (expired, probe + f'?uid={UID}'):
                    answer = self.browser().get(harmless)
                    self.assertEqual((answer.status_code, answer.json()), (200, {'is_setup_completed': True}))

    def test_signed_status_reads_one_pair_and_returns_503_when_unknown(self):
        self.connect()
        url = self.link(STATUS, scope='status')
        with patch.object(self.redis, 'mget', wraps=self.redis.mget) as read:
            self.assertEqual(self.browser().get(url).json(), {'is_setup_completed': True})
            read.assert_called_once_with(f'notion_crm_api_key:{UID}', f'notion_database_id:{UID}')
        with patch.object(self.redis, 'mget', side_effect=RedisError('down')):
            self.assertEqual(self.browser().get(url).status_code, 503)
        del self.redis.store[f'notion_database_id:{UID}']
        self.assertEqual(self.browser().get(url).status_code, 503)

    def test_signed_status_tells_the_truth(self):
        self.connect()
        for uid, connected in ((UID, True), (OTHER, False)):
            answer = self.browser().get(self.link(STATUS, uid, 'status'))
            self.assertEqual(answer.json(), {'is_setup_completed': connected})


if __name__ == '__main__':
    unittest.main()
