"""Loopback reads for a single Home disclosure or one builder pass."""

from datetime import timedelta
import time
from unittest.mock import Mock

import pytest
from google.cloud import firestore

from database import conversations, conversations_v3
from database.conversations_v3_fence import ProcessingPersistenceFenced
from testing.firestore_read_budget import delta_reads, snapshot_reads
from tests.integration.test_conversations_v3_fewer_requests_firestore import DAY, pair as pair, recording
from tests.integration.test_recording_intervals_emulator import span
from utils.conversations import media_disclosure as media, recording_intervals as intervals
from utils.conversations.v3 import Conflict
from utils.other.list_budget import ListReadBudget


def _card() -> dict:
    return recording('card', DAY, 3, recording=False, v3_pending=False, v3_derived=True, v3_recording_ids=['source'])


def test_home_reuses_source_and_claimant_marker_only_until_reload(pair):
    arm = pair.old
    uid = arm.user.id
    arm.user.collection('deleted_conversations').document('neighbor').set({'id': 'neighbor'})
    source = arm.coll.document('source')
    source.set(recording('source', DAY, 3, claims=[span(8, 22, 'card'), span(0, 8, 'neighbor')]))
    card = _card()
    compact = dict(card)
    compact.pop('transcript_segments')
    reads = []

    def reload(ids):
        assert ids == ['card']
        reads.append(delta_reads(before).reads)
        source.update({'v3_audio_erased': True})
        return [card]

    before = snapshot_reads()
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 10)
    views = media.page_views(uid, [compact], budget, reload, prefetched={'markers': media.has_markers(uid)})
    assert views == {'card': None}
    # Previously 10 before reload (including the marker probe), then four fresh reads.
    assert (reads, delta_reads(before).reads) == ([7], 11)
    assert budget.docs_scanned == 11


@pytest.mark.parametrize('flag,expected', [({}, 3), ({'has_sync_speech': None}, 3), ({'has_sync_speech': False}, 1)])
def test_home_compact_copy_probes(pair, flag, expected):
    arm = pair.old
    arm.coll.document('source').set(recording('source', DAY, 3, claims=[span(0, 22, 'card')]))
    row = {**_card(), **flag}
    row.pop('transcript_segments')
    load = Mock()
    before = snapshot_reads()
    assert media.page_views(arm.user.id, [row], None, load) == {}
    load.assert_not_called()
    # One source and, unless live-only, both field probes.
    assert delta_reads(before).reads == expected


@pytest.mark.parametrize('field', intervals.PROBE_FIELDS)
def test_two_recordings_share_one_exhaustive_fence_and_detect_a_new_cut(pair, field):
    arm = pair.old
    uid = arm.user.id
    old = DAY - timedelta(days=7)
    batch = arm.client.batch()
    for i in range(65):
        cut = dict(start=old, end=old + timedelta(seconds=1), conversation_id='part')
        batch.set(arm.coll.document(f'old-{i}'), {'started_at': old, field: [cut]})
    for i in range(200):
        batch.set(arm.coll.document(f'near-{i}'), {'started_at': DAY})
    batch.commit()
    rows: dict[str, dict] = {rid: recording(rid, DAY, 1) for rid in ('first', 'second')}
    for row in rows.values():
        row['transcript_segments'][0]['speaker_id_scope'] = 'sync:unit'

    @firestore.transactional
    def check(tx):
        intervals.check_builder_evidence(uid, rows, arm.client, tx)

    before = snapshot_reads()
    _, held = intervals.builder_evidence(uid, list(rows.values()), {}, rows, derive=False)
    assert not held
    planned = delta_reads(before).reads
    check(arm.client.transaction())
    # The old overflow path also read 200 conversations at planning and again at commit.
    assert (planned, delta_reads(before).reads) == (66, 132)
    arm.coll.document('near-199').update({field: [span(0, 5)]})
    with pytest.raises(Conflict, match='source_changed'):
        check(arm.client.transaction())


def test_delete_while_writing_notes_invalidates_admission(pair):
    arm = pair.old
    uid = arm.user.id
    row = _card()
    row['transcript_segments'][0]['speaker_id_scope'] = 'sync:unit'
    arm.coll.document('source').set(recording('source', DAY, 3, claims=[span(0, 22, 'card')]))
    admitted = media.admit_text(uid, 'card', row)
    check = media.refuse_deleted_text(uid, 'card', row, admitted=admitted)
    origin: dict = recording('origin', DAY, 1, deleted_spans=[span(0, 6)])
    origin['transcript_segments'][0]['text'] = row['transcript_segments'][0]['text']
    arm.coll.document('origin').set(origin)
    arm.user.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    with pytest.raises(ProcessingPersistenceFenced):
        check(None)


@pytest.mark.parametrize('scope', ['sync:unit', 'final:batch:unit'])
def test_transcript_replacement_writes_sync_flag_in_the_same_update(pair, scope):
    arm = pair.old
    row = _card()
    doc = arm.coll.document('card')
    doc.set(conversations.encode_conversation_for_write(arm.user.id, row))
    assert doc.get().get('has_sync_speech') is False
    row['transcript_segments'][0]['speaker_id_scope'] = scope
    patch = {'transcript_segments': row['transcript_segments'], 'has_sync_speech': False}
    if scope.startswith('final:'):
        patch['sync_live_target'] = False
    encoded = conversations.encode_conversation_for_write(arm.user.id, patch)
    assert 'transcript_segments' in encoded and encoded['has_sync_speech'] is True
    doc.update(encoded)
    assert doc.get().get('has_sync_speech') is True


@pytest.mark.parametrize('second_lane,expected', [('batch_live_v1', 8), (None, 12)])
def test_two_source_notes_check_both_snapshots(pair, second_lane, expected):
    arm = pair.old
    uid = arm.user.id
    row: dict = dict(_card(), v3_recording_ids=['first', 'second'], sync_content_revision=1)
    row['transcript_segments'][0]['speaker_id_scope'] = 'final:batch:unit'
    for rid, lane in [('first', 'batch_live_v1'), ('second', second_lane)]:
        arm.coll.document(rid).set(recording(rid, DAY, 3, record_lane_owner=lane, claims=[span(0, 22, 'card')]))
    before = snapshot_reads()
    card = media.admit_text(uid, 'card', row)
    media.refuse_deleted_text(uid, 'card', row, admitted=card)(None)
    # Four source/marker reads per pass. An unclassified source retains both copy probes.
    assert delta_reads(before).reads == expected


def test_transfer_never_leaves_a_live_only_target(pair):
    arm = pair.old
    source = {'id': 'from', 'v3_recording_ids': ['source']}
    target = dict(_card(), has_sync_speech=False)
    arm.coll.document('source').set(recording('source', DAY, 3, claims=[span(0, 22, 'from')]))
    arm.coll.document('from').set(source)
    arm.coll.document('card').set(target)
    conversations_v3.transfer_claims(arm.user.id, [source], target, firestore_client=arm.client)
    assert arm.coll.document('source').get().get('claims')[0]['conversation_id'] == 'card'
    assert arm.coll.document('card').get().get('has_sync_speech') is True
