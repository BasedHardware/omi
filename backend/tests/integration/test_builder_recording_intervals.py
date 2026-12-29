"""A new sync recording after its matching card has left the builder's closure."""

from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from database import conversation_tombstones as markers, conversations_v3 as store, go_conversation_purge
from database import conversations_v3_leases as leases, conversations_v3_processing as writers
from tests.integration.test_conversations_v3_fewer_requests_firestore import (
    DAY,
    answer,
    pair as pair,
    recording,
    whole_prompt,
)
from utils.conversations import lifecycle, recording_intervals
from utils.conversations.v3 import service


def complete(arm, rid):
    uid, cid = arm.user.id, arm.conversation_of(rid)
    ref = arm.coll.document(cid)
    token = leases.acquire(uid, 'summary-' + cid, firestore_client=arm.client)
    try:
        snap = ref.get()
        writers.store_summary(
            uid,
            cid,
            token,
            snap.update_time,
            {'title': 'Planning', 'overview': 'Trip plans', 'sections': []},
            snap.get('finished_at'),
            firestore_client=arm.client,
        )
    finally:
        leases.release(uid, 'summary-' + cid, token, firestore_client=arm.client)
    if ref.get().get('status') == 'processing':
        assert lifecycle.complete(uid, cid)
    row = store.decode_row(uid, ref.get())
    assert row is not None
    assert row['status'] == 'completed' and row['home_list_visible']
    return row


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case',
    [
        'later',
        'earlier',
        'pending',
        'outside',
        'append',
        'unplaced',
        'unplaced_other',
        'unplaced_outside',
        'mixed_timeout',
        'mixed_overflow',
        'mixed_sync',
        'old_overflow',
        'old_malformed',
        'mixed',
        'overflow_race',
        'unrelated',
        'unknown_actor',
        'kept_by_merge',
        'sync_merged_into',
        'erased_with',
        'not_by_person',
        'race',
        'timeout',
        'unreadable',
        'missing_text',
        'missing_id',
        'malformed',
        'overflow',
    ],
)
async def test_new_recording(pair, monkeypatch, case):
    arm = pair.new
    uid = arm.user.id
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'key')
    a: dict = recording('a', DAY, 12)
    arm.coll.document('a').set(a)
    start = DAY + timedelta(seconds=-3 if case == 'earlier' else 1)
    b: dict = recording(
        'b',
        start,
        24 if case in ('outside', 'append', 'unplaced_outside') else 12,
        sync_live_target=False,
        sync_content_revision=1,
    )
    for i, line in enumerate(b['transcript_segments']):
        line['speaker_id_scope'] = 'sync:device'
        if case.startswith('unplaced'):
            line['audio_alignment'] = 'unplaced'
        line['text'] = (
            a['transcript_segments'][i]['text']
            if i < 12 and case not in ('unrelated', 'unplaced_other')
            else f'This orchard has {i} green apple trees growing next to our house by the river bank'
        )
    ref = arm.coll.document('b')
    if case == 'pending':
        ref.set(b)
    assert (await arm.run(monkeypatch))['result'] == 'committed'
    cid = complete(arm, 'a')['id']
    with markers.defer_batch_purges(uid):
        markers.record_deletion(
            uid, cid, expected_exists=True, voice_samples_too=True, owes=markers.DeleteScope.EVERYTHING
        )
    card = arm.coll.document(cid)
    go_conversation_purge.delete_document(arm.client, card, uid, cid)
    assert not card.get().exists
    original = arm.coll.document('a')
    spans = original.get().get('deleted_spans')
    marker = arm.user.collection('deleted_conversations').document(cid)
    assert marker.get().get('erases_voice_samples') is True
    if case == 'pending':
        assert not ref.get().get('claims') and not ref.get().get('v3_pending')
        assert store.mark_pending(uid, 'b', firestore_client=arm.client)
    else:
        ref.set(b)
    mixed = case.startswith('mixed') or case in ('old_malformed', 'old_overflow')
    if mixed:
        other: dict = recording('live', DAY + timedelta(hours=5), 12)
        if case == 'mixed_sync':
            for line in other['transcript_segments']:
                line['speaker_id_scope'] = 'sync:other'
        arm.coll.document('live').set(other)
    if case in ('old_overflow', 'old_malformed', 'overflow_race'):
        old = DAY - timedelta(days=400)
        for i in range({'old_malformed': 1, 'old_overflow': 64, 'overflow_race': 65}[case]):
            cut = dict(spans[0], start=old, end=None if case == 'old_malformed' else old + timedelta(seconds=5))
            arm.coll.document(f'old{i}').set({'started_at': old, 'deleted_spans': [cut]})
    if case == 'unknown_actor':
        marker.set({'deleted_at': DAY})
    elif case in ('kept_by_merge', 'sync_merged_into', 'erased_with'):
        marker.update({case: 'survivor'})
    elif case == 'not_by_person':
        marker.update({'delete_scope': 'not_by_person'})
    elif case in ('timeout', 'mixed_timeout'):
        get = type(marker).get

        def read(doc, *args, **kw):
            if doc == marker:
                raise TimeoutError
            return get(doc, *args, **kw)

        monkeypatch.setattr(type(marker), 'get', read)
    elif case == 'unreadable':
        original.update({'transcript_segments': []})
    elif case == 'missing_text':
        original.update({'transcript_segments': [{'start': 0, 'end': 6}]})
    elif case == 'missing_id':
        original.update({'deleted_spans': [dict(spans[0], conversation_id=None)]})
    elif case in ('malformed', 'mixed', 'mixed_sync'):
        original.update({'deleted_spans': [dict(spans[0], end=DAY - timedelta(seconds=1))]})
    elif case in ('overflow', 'mixed_overflow'):
        for i in range(129):
            arm.coll.document(f'extra{i}').set({'started_at': DAY, 'deleted_spans': spans})
    elif case in ('race', 'overflow_race'):
        original.update({'deleted_spans': []})

    def outline(_, messages):
        if case in ('race', 'overflow_race'):
            original.update({'deleted_spans': spans})
        return answer(messages, by=whole_prompt)

    model, summaries = Mock(side_effect=outline), AsyncMock(return_value='done')
    monkeypatch.setattr(service.models, 'outline', model)
    monkeypatch.setattr(service.handoff, 'hand_off', summaries)
    monkeypatch.setattr(service, '_after_summaries', AsyncMock())
    monkeypatch.setattr(service, 'enqueue', Mock())
    races = Mock()
    monkeypatch.setattr(service.metrics, 'RACES', races)
    retry = case.startswith('mixed') or case in (
        'timeout',
        'unreadable',
        'missing_text',
        'missing_id',
        'malformed',
        'overflow',
    )
    race = case in ('race', 'overflow_race')
    outcome = await service.reconcile(uid, background=True)
    assert outcome == ('blocked' if retry else 'raced' if race else 'committed')
    if retry:
        lease = arm.user.collection('conversation_v3_leases').document('builder').get().to_dict()
        assert lease['v3_blocked_reason'] == 'copy_evidence_unavailable' and lease['v3_backoff_until']
    assert ref.get().get('transcript_segments') == b['transcript_segments']
    if mixed:
        assert complete(arm, 'live')['v3_recording_ids'] == ['live']
        assert model.called and 'of a about the plan' not in str(model.call_args_list)
    if retry or race or mixed or case in ('later', 'earlier', 'pending', 'unplaced'):
        assert not any(
            s.to_dict().get('v3_derived') and 'b' in s.to_dict()['v3_recording_ids'] for s in arm.coll.stream()
        )
        assert not ref.get().get('claims')
        assert ref.get().get('v3_pending') == (retry or race)
        if not mixed:
            summaries.assert_not_called()
            if race:
                assert model.called
                races.labels.assert_called_once_with('source_changed')
            else:
                model.assert_not_called()
        return
    result = complete(arm, 'b')
    expected = (
        b['transcript_segments'][12:] if case in ('outside', 'append', 'unplaced_outside') else b['transcript_segments']
    )
    assert [s['text'] for s in result['transcript_segments']] == [s['text'] for s in expected]
    if case in ('outside', 'append', 'unplaced_outside'):
        assert model.called and 'Synthetic line' not in str(model.call_args_list)
        if case == 'append':
            lines = b['transcript_segments']
            for i in range(24, 27):
                lines.append(
                    dict(lines[-1], id=f'b-s{i}', text=f'Harvest {i} begins tomorrow', start=i * 8, end=i * 8 + 6)
                )
            ref.update(
                {
                    'transcript_segments': lines,
                    'finished_at': start + timedelta(seconds=214),
                    'sync_content_revision': 2,
                }
            )
        assert store.mark_pending(uid, 'b', firestore_client=arm.client)
        model.reset_mock()
        assert await service.reconcile(uid, background=True) == 'committed'
        cards = [store.decode_row(uid, s) for s in arm.coll.stream() if s.to_dict().get('v3_derived')]
        words = [line['text'] for card in cards if card for line in card['transcript_segments']]
        assert words and 'Synthetic line' not in str(words) and 'Synthetic line' not in str(model.call_args_list)
        if case == 'append':
            assert 'Harvest 26 begins tomorrow' in words


@pytest.mark.asyncio
@pytest.mark.parametrize('batch', [False, True])
async def test_live_pass_skips_range_queries(pair, monkeypatch, batch):
    arm = pair.new
    row: dict = recording('live', DAY, 12)
    if batch:
        row['record_lane_owner'] = 'batch_live_v1'
        for line in row['transcript_segments']:
            line['speaker_id_scope'] = 'final:batch:unit'
    read = Mock(side_effect=AssertionError('unexpected interval read'))
    monkeypatch.setattr(recording_intervals, 'evidence', read)
    arm.coll.document('live').set(row)
    assert (await arm.run(monkeypatch))['result'] == 'committed'
    read.assert_not_called()
