"""Compact Home rows require explicit evidence before skipping copy checks."""

from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from tests.unit.test_recording_intervals_unknown import AT, Client, Doc, card, record
from utils.conversations import media_disclosure as media, recording_intervals as intervals


@pytest.mark.parametrize(
    'fields,needed',
    [
        ({}, True),
        ({'has_sync_speech': None}, True),
        ({'has_sync_speech': 0}, True),
        ({'has_sync_speech': True}, True),
        ({'has_sync_speech': False}, False),
        ({'has_sync_speech': False, 'sync_content_revision': 1}, True),
        ({'has_sync_speech': False, 'sync_live_target': False}, True),
    ],
)
def test_compact_probes(fields, needed):
    row = dict(id='card', v3_recording_ids=['source'], started_at=AT, **fields)
    assert intervals.has_sync(row) is needed
    assert media.disclosure_probes_needed([row]) == (True, needed)
    client = Client([])
    assert intervals.evidence('owner', [row], cards=True, client=client) == {}
    assert client.reads == (2 if needed else 0)


def test_legacy_projection_keeps_its_read_path():
    row = {'id': 'legacy'}
    client = Client([])
    assert intervals.has_sync(row)
    assert media.disclosure_probes_needed([row]) == (False, False)
    assert intervals.evidence('owner', [row], cards=True, client=client) == {}
    assert client.reads == 0


@pytest.mark.parametrize('failure', ['incomplete', 'retryable'])
def test_uncertain_shared_sources_force_a_fresh_read(monkeypatch, failure):
    client = Mock()
    monkeypatch.setattr(media, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(media, 'deleted_ids', Mock(return_value=set()))
    shared = intervals.Sources(client, None)
    setattr(shared, failure, True)
    read = Mock(return_value={})
    monkeypatch.setattr(intervals, 'evidence', read)
    full = card()
    compact = dict(full, sync_content_revision=1)
    compact.pop('transcript_segments')
    reload = Mock(return_value=[full])
    media.visible_cards('owner', [compact], owner=True, load=reload, budget=Mock(), copy_sources=shared)
    with pytest.raises(media.CardUnreadable):
        media.read_card('owner', 'card', full, owner=True, for_notes=True, copy_sources=shared)
    reload.assert_called_once_with(['card'])
    read.assert_called_once()
    assert read.call_args.args[1] == [full]


def test_unread_source_retries_once_for_equal_windows_and_holds_both(monkeypatch):
    client = Client([Doc('lost', record())], changed={'lost'})
    monkeypatch.setattr(intervals, 'get_firestore_client', lambda: client)
    now = datetime.now(timezone.utc)
    rows = {key: dict(card(), id=key, v3_pending=True, v3_pending_since=now) for key in ('first', 'second')}
    sources, held = intervals.builder_evidence('owner', list(rows.values()), {}, rows, derive=False)
    assert held == {'first', 'second'}
    assert all(source is not None and source.incomplete and source.retryable for source in sources.values())
    # Two probes for the pass and two for the shared retry, previously six.
    assert client.reads == 4
