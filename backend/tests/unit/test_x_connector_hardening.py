"""#20185 — X connector OAuth hardening.

Authorize and consume state with registered application callback URLs.
Verify both HTML redirect contexts and the provider error response.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import pytest
from unittest.mock import Mock
from fakeredis import FakeRedis

import routers.x_connector as x_router
from utils.x_connector import sanitize_redirect_url
from utils import x_connector


@pytest.mark.parametrize(
    'url',
    [
        'omi-foo://x/callback',
        'omi-omi-://x/callback',
        'omi-omi--test://x/callback',
        'omi-omi-test-://x/callback',
        'omi-omi-test--one://x/callback',
        'omi-omi-Test://x/callback',
        'omi-omi_test://x/callback',
        'omi-omi-test.1://x/callback',
        'omi-omi-test+one://x/callback',
        'omi-omi-test://other/callback',
        'omi-omi-test://x/other',
        'omi-omi-test://x/callback/',
        'omi-omi-test://x/callback?',
        'omi-omi-test://x/callback?next=https://evil.example',
        'omi-omi-test://x/callback#',
        'omi-omi-test://x/callback#fragment',
        'omi-omi-test://user@x/callback',
        'omi-omi-test://x:80/callback',
        'omi-omi-test://X/callback',
        'omi-omi-test://x/%63allback',
        'omi-omi-test://x/call\nback',
        'https://x/callback',
        'http://localhost/x/callback',
        'omi-omi-' + 'a' * 2048 + '://x/callback',
        'javascript:alert(1)',
        'javascript://x%0aalert(1)',
        'data:text/html,<script>alert(1)</script>',
        'vbscript:msgbox(1)',
        'file:///etc/passwd',
        'ftp://x.test',
        'https://evil.example/land',
        'https://omi.me.evil.example/land',
        'https://omi.me@evil.example/land',
        'https://evil.example@omi.me/land',
        r'https://evil.example\.omi.me/land',
        'https://notomi.me/land',
        'https://omi.me:65536/land',
        'http://omi.me/land',
        'http://localhost.evil.example/land',
        'https://localhost/land',
        'omi-computer-dev://done',
        'https://omi.me/x/done',
        'https://app.omi.me/x/done',
        'https://h.omi.me/x/done',
        'http://127.0.0.1:3000/cb',
        'https://example.test/x/callback',
        'http://localhost:3000/cb',
        'omi://oauth/success',
        'omi://done\nX-Injected: 1',  # CRLF injection into the redis state field
        'omi://done\r\nsmi://evil',
        'omi://a\tb',  # embedded control char
        'x' * 3000,
        '',
        '   ',
        None,
        42,
    ],
)
def test_unsafe_redirect_urls_rejected(url):
    assert sanitize_redirect_url(url) is None


@pytest.mark.parametrize(
    'url',
    [
        'omi-omi-subagent-test://x/callback',
        'omi-omi-e2e-1://x/callback',
        'omi-omi-9://x/callback',
        'omi://x/callback',
        # signed/production macOS build registers this scheme — dropping it
        # breaks X connect on release builds (dev builds use -dev).
        'omi-computer://x/callback',
        'omi-computer-dev://x/callback',
    ],
)
def test_safe_redirect_urls_pass(url):
    assert sanitize_redirect_url(url) == url


def test_redirect_html_escapes_meta_and_js_contexts():
    # A URL carrying '"><script> must be inert in BOTH injection sinks.
    resp = x_router._redirect_html('omi://done" onclick="alert(1)" <script>bad()</script>', True, 'ok')
    body = resp.body.decode()
    assert 'omi://done&quot;' in body  # attribute-escaped in the meta refresh
    assert 'onclick=\\"alert' in body or '&quot;' in body
    assert '\\u003cscript\\u003e' in body  # < > are escaped in the JS literal
    assert '<script>bad()' not in body  # the raw payload is gone


def test_redirect_html_round_trip_clean():
    body = x_router._redirect_html('omi://done?x=1&y=2', True, 'Linked').body.decode()
    assert 'omi://done?x=1&amp;y=2' in body  # & escaped in the attribute context


def test_stored_state_hands_the_registered_callback_to_one_consumer(monkeypatch):
    cache = FakeRedis()
    cache.set('x_oauth_state:fixture', 'owner\nverifier\nomi-computer-dev://x/callback')
    monkeypatch.setattr(x_connector.redis_db, 'r', cache)

    assert x_connector.consume_oauth_state('fixture')['success_redirect_url'] == 'omi-computer-dev://x/callback'
    assert x_connector.consume_oauth_state('fixture') is None


def test_stored_legacy_state_uses_the_default_callback(monkeypatch):
    cache = FakeRedis()
    cache.set('x_oauth_state:legacy', 'owner\nverifier\nhttps://example.test/x/callback')
    monkeypatch.setattr(x_connector.redis_db, 'r', cache)

    assert x_connector.consume_oauth_state('legacy')['success_redirect_url'] == ''


@pytest.mark.asyncio
async def test_provider_errors_return_a_stable_callback_code():
    response = await x_router.x_oauth_callback(None, code=None, state=None, error='provider_error')

    assert 'omi://x/callback?error=access_denied' in response.body.decode()
    assert 'provider_error' not in response.body.decode()


def test_build_authorize_url_fails_closed_on_bad_redirect(monkeypatch):
    import utils.x_connector as xc

    monkeypatch.setattr(xc, 'is_oauth_configured', lambda: True)
    with pytest.raises(ValueError):
        xc.build_authorize_url('u1', success_redirect_url='javascript:alert(1)')


@pytest.mark.asyncio
async def test_pending_deletion_x_sync_skips_before_loading_integration_credentials(monkeypatch):
    import utils.x_connector as xc

    get_integration = Mock()
    monkeypatch.setattr(xc, 'account_deletion_blocks_user_work', lambda _uid: True)
    monkeypatch.setattr(xc.users_db, 'get_integration', get_integration)

    result = await xc.sync_x_for_user('pending-owner')

    assert result == {
        'success': False,
        'skipped': 'account_deletion',
        'new_posts': 0,
        'memories_created': 0,
    }
    get_integration.assert_not_called()
