"""Maintenance notice: one flag store rule, served on the channels released apps already render.

Covers the mobile payload (``/v1/announcements/pending``), the default-off state, the per-uid
gate and the payload override. apid serves the macOS banner (backend-go/internal/api/updates).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.announcements as announcements_router
from utils import maintenance_notice, omi_flags
from utils.omi_flags import FlagRule, Snapshot
from utils.other import endpoints as auth_endpoints

UID = 'user-1'
NOTICE_ID = 'maintenance-2026-12-05'
BEFORE_STOP = datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc)
_FULL = json.dumps(
    {
        'id': 'maintenance-2026-12-12',
        'title': 'Scheduled maintenance Saturday Dec 12, 3–5 AM ET',
        'body': 'Back soon.',
        'show_until': '2026-12-13T10:00:00Z',
    }
)


def _rules(**fields) -> Snapshot:
    rule = FlagRule(key=maintenance_notice.MAINTENANCE_NOTICE_FLAG_KEY, **fields)
    return Snapshot(version=1, rules={rule.key: rule})


@pytest.fixture
def store(monkeypatch):
    """Serve a flag snapshot; the default is the shipped state, no rule."""
    state = {'snapshot': Snapshot(version=1, rules={})}
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: state['snapshot'])
    maintenance_notice._parsed.cache_clear()
    yield state
    maintenance_notice._parsed.cache_clear()


@pytest.fixture
def before_stop(monkeypatch):
    real = maintenance_notice.datetime

    class _Clock(real):
        @classmethod
        def now(cls, tz=None):
            return BEFORE_STOP

    monkeypatch.setattr(maintenance_notice, 'datetime', _Clock)


@pytest.fixture
def mobile_client():
    app = FastAPI()
    app.include_router(announcements_router.router)
    app.dependency_overrides[auth_endpoints.get_current_user_uid] = lambda: UID
    with (
        patch.object(announcements_router, 'get_pending_announcements', return_value=[]),
        patch.object(announcements_router, 'is_announcement_dismissed', return_value=False) as dismissed,
    ):
        yield TestClient(app), dismissed


def _pending(client: TestClient):
    return client.get('/v1/announcements/pending?app_version=1.0.530%2B700&platform=ios&trigger=app_launch')


# --- default off ---


def test_no_rule_shows_nothing(store, before_stop, mobile_client):
    client, _ = mobile_client
    assert _pending(client).json() == []


def test_inactive_rule_shows_nothing_on_mobile(store, before_stop, mobile_client):
    store['snapshot'] = _rules(active=False, rollout_percentage=100)
    client, _ = mobile_client
    assert _pending(client).json() == []


# --- mobile payload ---


def test_mobile_gets_dismissible_announcement_first(store, before_stop, mobile_client):
    store['snapshot'] = _rules(active=True, rollout_percentage=100)
    client, _ = mobile_client
    stored = maintenance_notice.as_announcement(maintenance_notice.DEFAULT_NOTICE).model_copy(update={'id': 'promo'})
    with patch.object(announcements_router, 'get_pending_announcements', return_value=[stored]):
        body = _pending(client).json()

    assert [a['id'] for a in body] == [NOTICE_ID, 'promo']
    notice = body[0]
    assert notice['type'] == 'announcement'
    assert notice['content'] == {
        'title': 'Scheduled maintenance Saturday Dec 5, 3–5 AM ET',
        'body': 'Syncing may pause briefly; your recordings are safe on your device and will sync automatically afterward.',
    }
    assert notice['display']['dismissible'] is True
    assert notice['display']['show_once'] is True
    assert notice['targeting']['trigger'] == 'immediate'


def test_mobile_allow_list_shows_one_account_only(store, before_stop, mobile_client):
    store['snapshot'] = _rules(active=True, rollout_percentage=0, allow_uids=frozenset({UID}))
    client, _ = mobile_client
    assert [a['id'] for a in _pending(client).json()] == [NOTICE_ID]
    assert maintenance_notice.notice_for_uid('someone-else') is None


def test_mobile_skips_a_dismissed_notice(store, before_stop, mobile_client):
    store['snapshot'] = _rules(active=True, rollout_percentage=100)
    client, dismissed = mobile_client
    dismissed.return_value = True
    assert _pending(client).json() == []
    dismissed.assert_called_once_with(UID, NOTICE_ID)


def test_dismiss_accepts_the_notice_id_without_an_announcements_doc(store, mobile_client):
    client, _ = mobile_client
    with (
        patch.object(announcements_router, 'get_announcement_by_id', return_value=None),
        patch.object(announcements_router, 'dismiss_announcement', return_value=True) as dismiss,
    ):
        ok = client.post(f'/v1/announcements/{NOTICE_ID}/dismiss', json={})
        missing = client.post('/v1/announcements/other/dismiss', json={})
    assert ok.status_code == 200
    dismiss.assert_called_once_with(UID, NOTICE_ID, False)
    assert missing.status_code == 404


# --- payload override and stop time ---


def test_payload_replaces_the_copy_and_dismiss_accepts_its_id(store, mobile_client):
    payload = {
        'id': 'maintenance-2026-12-12',
        'title': 'Scheduled maintenance Saturday Dec 12, 3–5 AM ET',
        'body': 'Back soon.',
        'show_until': '2026-12-13T10:00:00Z',
    }
    store['snapshot'] = _rules(active=True, rollout_percentage=100, payload=json.dumps(payload))
    notice = maintenance_notice.notice_for_uid(UID, now=datetime(2026, 12, 12, 8, tzinfo=timezone.utc))
    assert notice is not None
    assert (notice.id, notice.title, notice.body) == (payload['id'], payload['title'], payload['body'])
    assert notice.cta_url == 'https://help.omi.me'
    assert maintenance_notice.notice_ids() == {NOTICE_ID, 'maintenance-2026-12-12'}


@pytest.mark.parametrize(
    'payload',
    [
        'not json',
        '[]',
        _FULL.replace('"Back soon."', '""'),
        _FULL.replace('2026-12-13T10:00:00Z', '2026-12-13T10:00:00'),
        _FULL[:-1] + ', "cta_url": "http://example.com"}',
        # A moved notice must not inherit the shipped stop time.
        '{"id": "maintenance-2026-12-12", "title": "Dec 12", "body": "Back soon."}',
    ],
)
def test_malformed_payload_is_off_and_counted_once(store, payload):
    store['snapshot'] = _rules(active=True, rollout_percentage=100, payload=payload)
    with patch.object(maintenance_notice, 'record_fallback') as fallback:
        for _ in range(3):
            assert maintenance_notice.notice_for_uid(UID, now=BEFORE_STOP) is None
    fallback.assert_called_once()
    assert fallback.call_args.kwargs['to_mode'] == 'disabled'


def test_notice_stops_after_show_until_even_with_the_rule_on(store):
    store['snapshot'] = _rules(active=True, rollout_percentage=100)
    stop = maintenance_notice.DEFAULT_NOTICE.show_until
    assert maintenance_notice.notice_for_uid(UID, now=stop - timedelta(seconds=1)) is not None
    assert maintenance_notice.notice_for_uid(UID, now=stop) is None
