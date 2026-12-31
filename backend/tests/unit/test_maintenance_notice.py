"""Maintenance notice flag evaluation, payload validation and expiry."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from utils import maintenance_notice, omi_flags
from utils.omi_flags import FlagRule, Snapshot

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


def test_no_rule_shows_nothing(store):
    assert maintenance_notice.notice_for_uid(UID, now=BEFORE_STOP) is None


def test_inactive_rule_shows_nothing(store):
    store['snapshot'] = _rules(active=False, rollout_percentage=100)
    assert maintenance_notice.notice_for_uid(UID, now=BEFORE_STOP) is None


def test_allow_list_shows_one_account_only(store):
    store['snapshot'] = _rules(active=True, rollout_percentage=0, allow_uids=frozenset({UID}))
    assert maintenance_notice.notice_for_uid(UID, now=BEFORE_STOP) == maintenance_notice.DEFAULT_NOTICE
    assert maintenance_notice.notice_for_uid('someone-else', now=BEFORE_STOP) is None


def test_payload_replaces_the_copy_and_adds_its_id(store):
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
