"""Only completed pages change the aggregate. Deletion proof follows the final card."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from database import audio_erasure_debt as debt
from utils.sync import retained_sources as retained


def test_daily_window_replaces_the_same_key_without_identifiers(monkeypatch):
    client, batch = Mock(), Mock()
    end = datetime(2026, 12, 27, 2, tzinfo=timezone(timedelta(hours=2)))
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'e' * 40)
    for count in (2, 1):
        debt.add_cap_window(batch, client, end - timedelta(days=1), end, unknown_link=count, partial=1, deferred=0)
    collections = client.collection
    collections.assert_called_with('audio_erasure_debt_windows')
    keys = [call.args[0] for call in collections.return_value.document.call_args_list]
    assert keys == ['cap_retained__20261226T000000Z__20261227T000000Z'] * 2
    assert batch.set.call_args.args[1] == {
        'schema_version': 1,
        'type': 'cap_retained',
        'revision': 'e' * 40,
        'window_start': end - timedelta(days=1),
        'window_end': end,
        'expires_at': end + timedelta(days=30),
        'unknown_link': 1,
        'partial': 1,
        'deferred': 0,
        'undated_transitions': None,
        'revisits': None,
        'unique_remaining': None,
        'round_complete': True,
    }


@pytest.mark.parametrize('manual', [True, False])
def test_merge_requires_carried_out_deletion_of_survivor(monkeypatch, manual):
    client = Mock()
    marker = client.collection.return_value.document.return_value.collection.return_value.document.return_value
    marker.get.return_value.to_dict.return_value = {'kept_by_merge': True} if manual else {'sync_merged_into': 'b'}
    monkeypatch.setattr(retained.cap_hold, 'get_firestore_client', lambda: client)
    resolve = Mock(side_effect=lambda db, uid, cid: (cid, 'deleted' if cid == 'a' else 'live'))
    monkeypatch.setattr(retained.archive_links, 'resolve', resolve)
    monkeypatch.setattr(retained.archive_links, 'manual_target', lambda *args: 'b')
    monkeypatch.setattr(retained.conversation_tombstones, 'deletion_of', lambda db, uid, cid: cid == 'b')
    removed = Mock(return_value=set())
    monkeypatch.setattr(retained.conversation_sources, 'deletions_carried_out', removed)
    assert retained._deleted('synthetic', {'a'}) == set()
    removed.assert_not_called()
    resolve.side_effect = lambda db, uid, cid: (cid, 'deleted')
    assert retained._deleted('synthetic', {'a'}) == set()
    removed.assert_called_once_with('synthetic', {'b'}, client=client)
    removed.return_value = {'b'}
    assert retained._deleted('synthetic', {'a'}) == {'a'}
    marker.get.return_value.to_dict.return_value = {'sync_merged_into': 'a'}
    assert retained._deleted('synthetic', {'a'}) == set()


def test_incomplete_page_does_not_replace_summary_and_retry_is_conditional(monkeypatch):
    client = Mock()
    progress = client.collection.return_value.document.return_value.get.return_value
    progress.exists = True
    before = datetime.now(timezone.utc)
    progress.to_dict.return_value = {'before': before, 'totals': {'unknown_link': 2}}
    batch = client.batch.return_value
    batch.commit.side_effect = [RuntimeError('interruption'), None]
    monkeypatch.setattr(retained.cap_hold, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(retained.store, 'retained_page', lambda *a, **kw: [])
    for _ in range(2):
        retained.daily_page()
    assert batch.commit.call_count == 2
    assert batch.set.call_args_list[0] == batch.set.call_args_list[1]
    assert batch.set.call_args.args[1]['unknown_link'] == 2
    assert batch.update.call_args.kwargs['option']._last_update_time == progress.update_time
