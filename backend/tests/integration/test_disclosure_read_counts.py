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
from tests.integration.test_recording_intervals_emulator import client_for, exported, span
from utils.conversations import media_disclosure as media, recording_intervals as intervals
from utils.conversations.v3 import Conflict
from utils.other.list_budget import ListReadBudget


def _card() -> dict:
    return recording(
        'card',
        DAY,
        3,
        recording=False,
        v3_pending=False,
        v3_derived=True,
        v3_recording_ids=['source'],
        sync_content_revision=1,
    )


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
    # Only positive tombstones are reused; unmarked source IDs are rechecked in visible_cards.
    assert (reads, delta_reads(before).reads) == ([8], 12)
    assert budget.docs_scanned == 12


def test_home_rechecks_unmarked_neighbor_deleted_before_visible_cards(pair, monkeypatch):
    arm = pair.old
    uid = arm.user.id
    markers = arm.user.collection('deleted_conversations')
    markers.document('unrelated').set({'id': 'unrelated'})
    source = arm.coll.document('source')
    source.set(
        recording(
            'source',
            DAY,
            3,
            claims=[span(0, 22, 'card'), span(0, 22, 'neighbor')],
        )
    )
    card = _card()
    compact = dict(card)
    compact.pop('transcript_segments')

    real_visible = media.visible_cards

    def delete_neighbor_before_visible(*args, **kwargs):
        markers.document('neighbor').set({'id': 'neighbor'})
        return real_visible(*args, **kwargs)

    monkeypatch.setattr(media, 'visible_cards', delete_neighbor_before_visible)
    # Give card an existing own cut so it enters visible_cards while neighbor starts unmarked.
    compact['deleted_spans'] = [span(0, 1, 'earlier')]
    card['deleted_spans'] = [span(0, 1, 'earlier')]
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 10)
    views = media.page_views(uid, [compact], budget, lambda ids: [card], prefetched={'markers': media.has_markers(uid)})
    # Neighbor's full-card claim is now marked deleted, so card's speech must not be shown.
    assert views['card'] is None


@pytest.mark.asyncio
async def test_clean_live_home_stays_within_page_budget(pair, monkeypatch):
    arm = pair.old
    batch = arm.client.batch()
    for i in range(50):
        rid, cid = f'source-{i}', f'card-{i}'
        card = dict(
            _card(),
            id=cid,
            deleted=False,
            discarded=False,
            structured={'title': 'Colors'},
            v3_recording_ids=[rid],
            has_sync_speech=False,
            has_sync_speech_revision=1,
        )
        batch.set(arm.coll.document(cid), card)
        batch.set(arm.coll.document(rid), recording(rid, DAY, 3, claims=[span(0, 22, cid)]))
    batch.commit()
    async with client_for(arm.user.id, monkeypatch) as client:
        before = snapshot_reads()
        response = await client.get('/v1/conversations?limit=50')
        reads = delta_reads(before).reads
    assert response.status_code == 200 and len(response.json()) == 50
    print(f'clean Home reads={reads}')
    # The loopback route uses 51 page reads and three clean-account probes.
    assert reads <= 54


@pytest.mark.parametrize(
    'flag,expected',
    [
        ({}, 3),
        ({'has_sync_speech': None}, 3),
        ({'has_sync_speech': False}, 3),
        ({'has_sync_speech': False, 'has_sync_speech_revision': 1}, 1),
        ({'has_sync_speech': False, 'has_sync_speech_revision': 1, 'sync_content_revision': 2}, 3),
    ],
)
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
@pytest.mark.parametrize('gap_days', [0, 14])
def test_overflow_fences_each_window_without_reading_the_gap(pair, field, gap_days):
    arm = pair.old
    uid = arm.user.id
    old = DAY - timedelta(days=7)
    batch = arm.client.batch()
    for i in range(65):
        cut = dict(start=old, end=old + timedelta(seconds=1), conversation_id='part')
        batch.set(arm.coll.document(f'old-{i}'), {'started_at': old, field: [cut]})
    rows: dict[str, dict] = {}
    for rid, start in [('first', DAY), ('second', DAY + timedelta(days=gap_days))]:
        row: dict = recording(rid, start, 1)
        rows[rid] = row
        row['transcript_segments'][0]['speaker_id_scope'] = 'sync:unit'
        for i in range(5):
            batch.set(arm.coll.document(f'{rid}-{i}'), {'started_at': start})
    batch.commit()
    if gap_days:
        for part in range(3):
            batch = arm.client.batch()
            for i in range(350):
                batch.set(arm.coll.document(f'gap-{part}-{i}'), {'started_at': DAY + timedelta(days=7)})
            batch.commit()

    @firestore.transactional
    def check(tx):
        intervals.check_builder_evidence(uid, rows, arm.client, tx)

    before = snapshot_reads()
    sources, held = intervals.builder_evidence(uid, list(rows.values()), {}, rows, derive=False)
    planned = delta_reads(before).reads
    check(arm.client.transaction())
    # Both passes scan ten documents. The old hull exhausted all eight pages in the gap.
    total = delta_reads(before).reads
    incomplete = any(getattr(source, 'incomplete', False) or intervals.can_retry(source) for source in sources.values())
    print(f'overflow days={gap_days} field={field} planned={planned} total={total} incomplete={incomplete}')
    assert (planned, total) == (76, 86)
    assert not held and not incomplete
    for rid, row in rows.items():
        ref = arm.coll.document(f'{rid}-0')
        start = row['started_at']
        ref.update({field: [dict(start=start, end=start + timedelta(seconds=5), conversation_id='part')]})
        with pytest.raises(Conflict, match='source_changed'):
            check(arm.client.transaction())
        ref.update({field: []})


def _seed_overflow(arm):
    # These sort before the final window's cut so the probes alone cannot see it.
    old = DAY - timedelta(days=200)
    cut = dict(start=old, end=old + timedelta(seconds=1), conversation_id='earlier')
    batch = arm.client.batch()
    for i in range(65):
        batch.set(arm.coll.document(f'old-{i}'), {'started_at': old, 'deleted_spans': [cut]})
    batch.commit()


@pytest.mark.parametrize('count,extra', [(12, 0), (2, 903)], ids=['sparse', 'dense-first'])
@pytest.mark.parametrize('during_plan', [True, False], ids=['deleted-copy', 'concurrent-cut'])
def test_overflow_reaches_last_recording(pair, count, extra, during_plan):
    arm = pair.old
    uid = arm.user.id
    _seed_overflow(arm)
    for first in range(0, extra, 400):
        batch = arm.client.batch()
        for i in range(first, min(first + 400, extra)):
            batch.set(arm.coll.document(f'filler-{i}'), {'started_at': DAY})
        batch.commit()

    rows: dict[str, dict] = {}
    batch = arm.client.batch()
    for i in range(count):
        rid = f'pending-{i}'
        row: dict = recording(rid, DAY + timedelta(days=2 * i), 1)
        row['transcript_segments'][0]['speaker_id_scope'] = 'sync:unit'
        rows[rid] = row
        batch.set(arm.coll.document(rid), row)
    last = rows[f'pending-{count - 1}']
    start = last['started_at']
    origin: dict = recording('origin', start, 1, v3_pending=False)
    origin['transcript_segments'][0]['text'] = last['transcript_segments'][0]['text']
    cut = dict(start=start, end=origin['finished_at'], conversation_id='removed')
    ref = arm.coll.document('origin')
    batch.set(ref, origin)
    batch.commit()

    def delete():
        batch = arm.client.batch()
        batch.update(ref, {'deleted_spans': [cut]})
        batch.set(arm.user.collection('deleted_conversations').document('removed'), {'erases_voice_samples': True})
        batch.commit()

    @firestore.transactional
    def check(tx):
        intervals.check_builder_evidence(uid, rows, arm.client, tx)

    if during_plan:
        delete()
    before = snapshot_reads()
    sources, held = intervals.builder_evidence(uid, list(rows.values()), {}, rows, derive=False)
    assert not held
    check(arm.client.transaction())
    reads = delta_reads(before).reads
    kept = len(last['transcript_segments'])
    print(f'last window count={count} extra={extra} deleted={during_plan} kept={kept} reads={reads}')
    if during_plan:
        assert kept == 0
        assert all(row['transcript_segments'] for row in rows.values() if row is not last)
    else:
        assert kept == 1
        delete()
        with pytest.raises(Conflict, match='source_changed'):
            check(arm.client.transaction())
    assert all(not intervals.unavailable(source) for source in sources.values())
    assert last['_v3_evidence']['probes'] == []


@pytest.mark.parametrize('count', [12, 50])
def test_sparse_overflow_home_avoids_full_transcript_reload(pair, count):
    arm = pair.old
    _seed_overflow(arm)
    batch = arm.client.batch()
    rows = []
    for i in range(count):
        cid, rid = f'card-{i}', f'source-{i}'
        start = DAY + timedelta(days=2 * i)
        end = start + timedelta(seconds=6)
        claim = dict(start=start, end=end, conversation_id=cid)
        batch.set(arm.coll.document(rid), recording(rid, start, 1, claims=[claim]))
        row: dict = recording(
            cid,
            start,
            1,
            recording=False,
            v3_pending=False,
            v3_derived=True,
            v3_recording_ids=[rid],
            sync_content_revision=1,
            deleted=False,
            discarded=False,
        )
        row['transcript_segments'][0]['speaker_id_scope'] = 'sync:unit'
        batch.set(arm.coll.document(cid), row)
        rows.append({key: value for key, value in row.items() if key != 'transcript_segments'})
    batch.commit()
    load = Mock(side_effect=lambda ids: conversations.get_conversations_by_id_without_photos(arm.user.id, ids))
    before = snapshot_reads()
    views = media.page_views(arm.user.id, rows, None, load)
    print(f'sparse Home count={count} reloads={load.call_count} reads={delta_reads(before).reads}')
    load.assert_not_called()
    assert views == {}


def test_revision_only_writer_invalidates_compact_classification(pair):
    arm = pair.old
    doc = arm.coll.document('card')
    doc.set(conversations.encode_conversation_for_write(arm.user.id, _card()))
    fields = [
        'id',
        'started_at',
        'v3_recording_ids',
        'sync_content_revision',
        'has_sync_speech',
        'has_sync_speech_revision',
    ]
    compact = doc.get(field_paths=fields).to_dict()
    assert not intervals.has_sync(compact)
    # A writer predating the hint atomically appends speech and advances only the content revision.
    doc.update({'sync_content_revision': 2, 'transcript_segments': [{'speaker_id_scope': 'sync:unit'}]})
    changed = doc.get(field_paths=fields).to_dict()
    assert intervals.has_sync(changed)
    before = snapshot_reads()
    assert intervals.evidence(arm.user.id, [changed], cards=True, client=arm.client) == {}
    assert delta_reads(before).reads == 2


def test_export_omits_internal_sync_hints(pair, monkeypatch):
    arm = pair.old
    row = dict(_card(), v3_recording_ids=[], has_sync_speech=False, has_sync_speech_revision=1)
    arm.coll.document('card').set(row)
    shown = exported(arm.user.id, monkeypatch)['card']
    assert 'has_sync_speech' not in shown and 'has_sync_speech_revision' not in shown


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
    assert doc.get().get('has_sync_speech_revision') == 1
    row['transcript_segments'][0]['speaker_id_scope'] = scope
    patch = {'transcript_segments': row['transcript_segments'], 'has_sync_speech': False, 'sync_content_revision': 2}
    if scope.startswith('final:'):
        patch['sync_live_target'] = False
    encoded = conversations.encode_conversation_for_write(arm.user.id, patch)
    assert 'transcript_segments' in encoded and encoded['has_sync_speech'] is True
    assert encoded['has_sync_speech_revision'] == 2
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
    target = dict(_card(), has_sync_speech=False, has_sync_speech_revision=1)
    arm.coll.document('source').set(recording('source', DAY, 3, claims=[span(0, 22, 'from')]))
    arm.coll.document('from').set(source)
    arm.coll.document('card').set(target)
    conversations_v3.transfer_claims(arm.user.id, [source], target, firestore_client=arm.client)
    assert arm.coll.document('source').get().get('claims')[0]['conversation_id'] == 'card'
    assert arm.coll.document('card').get().get('has_sync_speech') is True
    assert arm.coll.document('card').get().get('has_sync_speech_revision') == 1
