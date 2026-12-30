"""A new sync recording after its matching card has left the builder's closure."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from google.api_core.exceptions import Aborted, RetryError, ServiceUnavailable

from database import conversation_tombstones as markers, conversations_v3 as store, go_conversation_purge
from database import conversations_v3_leases as leases, conversations_v3_processing as writers
from tests.integration.test_conversations_v3_fewer_requests_firestore import (
    DAY,
    answer,
    pair as pair,
    recording,
    segment,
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
        'middle',
        'middle_append',
        'middle_completed',
        'unplaced_middle',
        'unplaced_middle_append',
        'defer_one',
        'defer_page',
        'defer_unbounded',
        'append',
        'unplaced',
        'unplaced_other',
        'unplaced_outside',
        'mixed_timeout',
        'marker_overdue',
        'mixed_overflow',
        'mixed_sync',
        'old_overflow',
        'old_malformed',
        'mixed',
        'overflow_race',
        'pending_write',
        'inside_edit',
        'outside_edit',
        'tx_unavailable',
        'tx_timeout',
        'tx_retry',
        'tx_aborted',
        'modified_cut',
        'blocked_cut',
        'removed_cut',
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
    middle = 'middle' in case
    if middle:
        start -= timedelta(seconds=96)
    b: dict = recording(
        'b',
        start,
        36 if middle else 24 if case in ('outside', 'append', 'unplaced_outside') else 12,
        sync_live_target=False,
        sync_content_revision=1,
    )
    cut_changes = ('modified_cut', 'blocked_cut', 'removed_cut', 'inside_edit')
    tx_errors = {
        'tx_unavailable': ServiceUnavailable('down'),
        'tx_timeout': TimeoutError(),
        'tx_retry': RetryError('retry', TimeoutError()),
        'tx_aborted': Aborted('abort'),
    }
    for i, line in enumerate(b['transcript_segments']):
        line['speaker_id_scope'] = 'sync:device'
        if case.startswith('unplaced'):
            line['audio_alignment'] = 'unplaced'
        index = i - 12 if middle else i
        line['text'] = (
            a['transcript_segments'][index]['text']
            if case not in tx_errors
            and 0 <= index < 12
            and case not in ('unrelated', 'unplaced_other', 'pending_write', 'outside_edit', *cut_changes)
            else f'This orchard has {i} green apple trees growing next to our house by the river bank'
        )
    retry = case in ('timeout', 'mixed_timeout', 'mixed_sync')
    if retry or case.startswith('defer_'):
        b['v3_pending_since'] = datetime.now(timezone.utc)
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
    if case.startswith('defer_'):
        monkeypatch.setenv('CONVERSATIONS_V3_BOUNDED_PENDING', 'off' if case == 'defer_unbounded' else 'on')
        # A transient marker failure holds the page while newer work remains eligible.
        count = 1 if case == 'defer_one' else 40
        if case == 'defer_one':
            arm.coll.document('first').set(recording('first', DAY + timedelta(hours=3), 12))
        for i in range(1, count):
            arm.coll.document(f'b{i}').set(dict(b, id=f'b{i}'))
    if case == 'unknown_actor':
        marker.set({'deleted_at': DAY})
    elif case in ('kept_by_merge', 'sync_merged_into', 'erased_with'):
        marker.update({case: 'survivor'})
    elif case == 'not_by_person':
        marker.update({'delete_scope': 'not_by_person'})
    elif retry or case.startswith('defer_') or case == 'marker_overdue':
        recovered = False
        get = type(marker).get

        def read(doc, *args, **kw):
            if doc == marker and not recovered:
                raise TimeoutError
            return get(doc, *args, **kw)

        monkeypatch.setattr(type(marker), 'get', read)
    elif case == 'unreadable':
        original.update({'transcript_segments': []})
    elif case == 'missing_text':
        original.update({'transcript_segments': [{'start': 0, 'end': 6}]})
    elif case == 'missing_id':
        original.update({'deleted_spans': [dict(spans[0], conversation_id=None)]})
    elif case == 'mixed':
        arm.coll.document('unknown').set({'started_at': DAY, 'deleted_spans': [dict(spans[0], end=None)]})
    elif case == 'malformed':
        original.update({'deleted_spans': [dict(spans[0], end=DAY - timedelta(seconds=1))]})
    elif case in ('overflow', 'mixed_overflow'):
        for i in range(129):
            arm.coll.document(f'extra{i}').set({'started_at': DAY, 'deleted_spans': spans})
    elif case in ('race', 'overflow_race'):
        original.update({'deleted_spans': []})
    elif case in ('pending_write', 'inside_edit', 'outside_edit'):
        original.update({'v3_pending': False})
        if case in ('inside_edit', 'outside_edit'):
            # Only the interval queries observe this recording, outside the builder's source closure.
            detached = arm.coll.document('detached')
            detached.set(dict(original.get().to_dict(), id='detached', claims=[]))
            original.update({'deleted_spans': []})
            original = detached

    pending_writes = []

    def outline(_, messages):
        if case in ('race', 'overflow_race'):
            original.update({'deleted_spans': spans})
        elif case == 'pending_write':
            store.mark_pending(uid, 'a', firestore_client=arm.client)
            pending_writes.append(original.get().get('v3_pending'))
        elif case in ('inside_edit', 'outside_edit'):
            lines = list(a['transcript_segments'])
            if case == 'inside_edit':
                lines[0] = dict(lines[0], text=b['transcript_segments'][0]['text'])
            else:
                lines.append(segment('a', 15))
            original.update({'transcript_segments': lines})
        elif case == 'modified_cut':
            original.update({'deleted_spans': [dict(spans[0], end=spans[0]['end'] + timedelta(seconds=1))]})
        elif case == 'blocked_cut':
            original.update({'send_blocked_spans': spans})
        elif case == 'removed_cut':
            original.update({'deleted_spans': []})
        return answer(messages, by=whole_prompt)

    model, summaries = Mock(side_effect=outline), AsyncMock(return_value='done')
    monkeypatch.setattr(service.models, 'outline', model)
    monkeypatch.setattr(service.handoff, 'hand_off', summaries)
    monkeypatch.setattr(service, '_after_summaries', AsyncMock())
    enqueue = Mock()
    monkeypatch.setattr(service, 'enqueue', enqueue)
    races = Mock()
    monkeypatch.setattr(service.metrics, 'RACES', races)
    attempts = []
    if case in tx_errors:
        read_intervals = recording_intervals.evidence

        def flaky(*args, **kw):
            if kw.get('transaction') is not None:
                attempts.append(kw['transaction'])
                if case != 'tx_aborted' or len(attempts) == 1:
                    raise tx_errors[case]
            return read_intervals(*args, **kw)

        monkeypatch.setattr(recording_intervals, 'evidence', flaky)
    race = case in ('race', 'overflow_race', *cut_changes) or (case in tx_errors and case != 'tx_aborted')
    outcome = await service.reconcile(uid, background=True)
    if case == 'timeout':
        assert outcome == 'raced' and ref.get().get('v3_pending') and not ref.get().get('claims')
        races.labels.assert_called_once_with('interval_evidence_unavailable')
        assert enqueue.call_args.kwargs['source'] == 'self_race'
        recovered = True
        assert await service.reconcile(uid, background=True) == 'committed'
        assert not ref.get().get('v3_pending') and not ref.get().get('claims')
        model.assert_not_called()
        summaries.assert_not_called()
        return
    assert outcome == ('raced' if race else 'committed')
    if case == 'tx_aborted':
        assert len(attempts) == 2 and attempts[0] is not attempts[1]
        races.labels.assert_not_called()
    if case == 'outside_edit':
        assert model.called and len(original.get().get('transcript_segments')) == 13
        races.labels.assert_not_called()
    if case == 'pending_write':
        assert pending_writes and all(pending_writes)
        races.labels.assert_not_called()
    if retry or case.startswith('defer_'):
        builder = arm.user.collection('conversation_v3_leases').document('builder')
        lease = builder.get().to_dict()
        assert not lease.get('v3_backoff_until') and not lease.get('v3_blocked_reason')
        due = lease[recording_intervals.RETRIES]
        assert due['b'] > datetime.now(timezone.utc)
        enqueue.assert_any_call(uid, source='self_backoff', at=due['b'], continuation='backoff')
        if case.startswith('defer_'):
            assert len(due) == (1 if case == 'defer_one' else 40)
            if case == 'defer_one':
                assert complete(arm, 'first')['v3_recording_ids'] == ['first']
                assert 'of a about the plan' not in str(model.call_args_list)
            else:
                model.assert_not_called()
            arm.coll.document('live').set(recording('live', DAY + timedelta(hours=5), 12))
            with monkeypatch.context() as check:
                check.setattr(recording_intervals, 'evidence', Mock(side_effect=AssertionError('early read')))
                assert await service.reconcile(uid, background=True) == 'committed'
            assert complete(arm, 'live')['v3_recording_ids'] == ['live']
            assert ref.get().get('v3_pending') and not ref.get().get('claims')
            recovered = True
            builder.update(
                {recording_intervals.RETRIES: dict(due, b=datetime.now(timezone.utc) - timedelta(seconds=1))}
            )
            assert await service.reconcile(uid, background=True) == 'committed'
            assert not ref.get().get('v3_pending') and not ref.get().get('claims')
            assert 'b' not in builder.get().get(recording_intervals.RETRIES)
            return
    assert ref.get().get('transcript_segments') == b['transcript_segments']
    if mixed:
        assert complete(arm, 'live')['v3_recording_ids'] == ['live']
        assert model.called and 'of a about the plan' not in str(model.call_args_list)
        if case == 'mixed_sync':
            assert 'of live about the plan' in str(model.call_args_list)
    if retry or race or mixed or case in ('later', 'earlier', 'pending', 'unplaced', 'overflow'):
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
                if case in tx_errors:
                    assert len(attempts) == 1
                    assert any(c.kwargs.get('source') == 'self_race' for c in enqueue.call_args_list)
            else:
                model.assert_not_called()
        return
    result = (
        store.decode_row(uid, arm.coll.document(arm.conversation_of('b')).get())
        if middle and case != 'middle_completed'
        else complete(arm, 'b')
    )
    assert result is not None
    expected = (
        b['transcript_segments'][12:] if case in ('outside', 'append', 'unplaced_outside') else b['transcript_segments']
    )
    if middle:
        expected = b['transcript_segments'][:12] + b['transcript_segments'][24:]
    assert [s['text'] for s in result['transcript_segments']] == [s['text'] for s in expected]
    if middle or case in ('outside', 'append', 'unplaced_outside'):
        assert model.called and 'Synthetic line' not in str(model.call_args_list)
        append = case.endswith('append') or case == 'middle_completed'
        if append:
            lines = b['transcript_segments']
            for i in range(len(lines), len(lines) + 3):
                lines.append(
                    dict(lines[-1], id=f'b-s{i}', text=f'Harvest {i} begins tomorrow', start=i * 8, end=i * 8 + 6)
                )
            ref.update(
                {
                    'transcript_segments': lines,
                    'finished_at': start + timedelta(seconds=lines[-1]['end']),
                    'sync_content_revision': 2,
                }
            )
        assert store.mark_pending(uid, 'b', firestore_client=arm.client)
        model.reset_mock()
        assert await service.reconcile(uid, background=True) == 'committed'
        cards = [store.decode_row(uid, s) for s in arm.coll.stream() if s.to_dict().get('v3_derived')]
        words = [line['text'] for card in cards if card for line in card['transcript_segments']]
        assert words and 'Synthetic line' not in str(words) and 'Synthetic line' not in str(model.call_args_list)
        assert sorted(words) == sorted(
            [s['text'] for s in expected] + ([s['text'] for s in b['transcript_segments'][-3:]] if append else [])
        )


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


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['pending', 'append', 'gap', 'gap_append', 'missing_part', 'timeout', 'deadline'])
async def test_open_multipart_claim(pair, monkeypatch, case):
    from database import transcript_multipart as parts, transcript_pointer

    arm = pair.new
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'key')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all')
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=328)
    a: dict = recording('a', start + timedelta(seconds=95), 12, v3_pending=False)
    b: dict = recording('b', start, 36, sync_live_target=False, sync_content_revision=1)
    lines = b['transcript_segments']
    for i, line in enumerate(lines):
        line['speaker_id_scope'] = 'sync:device'
        if 12 <= i < 24:
            line['text'] = a['transcript_segments'][i - 12]['text']
        else:
            line['text'] = f'This orchard has {i} green apple trees growing next to our house by the river bank'

    def cut():
        a['deleted_spans'] = [{'conversation_id': 'prior', 'start': a['started_at'], 'end': a['finished_at']}]
        arm.coll.document('a').set(a)
        arm.user.collection('deleted_conversations').document('prior').set({'erases_voice_samples': True})

    gap = case.startswith('gap')
    if gap:
        cut()
    source = arm.coll.document('b')
    source.set(b)
    live_mp: dict | None = recording('live_mp', start - timedelta(hours=5), 36) if case == 'deadline' else None
    if live_mp is not None:
        arm.coll.document('live_mp').set(live_mp)
    # Use small parts to exercise real publication, loading and verification on a short recording.
    monkeypatch.setattr(parts, '_SEGMENTS_PER_PART', 12)
    with monkeypatch.context() as first:
        first.setattr(parts, 'INLINE_TARGET', 1)
        assert (await arm.run(first))['result'] == 'committed'
    card = arm.coll.document(arm.conversation_of('b'))
    before = card.get()
    assert before.get('status') == 'in_progress'
    manifest = parts.Manifest.parse(before.get('transcript_segments'))
    expected = lines[:12] + lines[24:] if gap else list(lines)
    prior = store.decode_row(arm.user.id, before)
    assert prior and [s['id'] for s in prior['transcript_segments']] == [s['id'] for s in expected]
    if not gap:
        cut()
    if case.endswith('append'):
        extra = [segment('b', i) for i in range(36, 39)]
        for line in extra:
            line['speaker_id_scope'] = 'sync:device'
        expected.extend(extra)
        source.update(
            {
                'transcript_segments': lines + extra,
                'finished_at': start + timedelta(seconds=312),
                'sync_content_revision': 2,
            }
        )
    claims = source.get().get('claims')
    live_card_id = None
    if case in ('missing_part', 'timeout', 'deadline'):
        if case == 'deadline':
            assert live_mp is not None
            live_card_id = arm.conversation_of('live_mp')
            assert parts.is_multipart(arm.coll.document(live_card_id).get().get('transcript_segments'))
            live_extra = [segment('live_mp', i) for i in range(36, 39)]
            arm.coll.document('live_mp').update(
                {
                    'transcript_segments': live_mp['transcript_segments'] + live_extra,
                    'finished_at': live_mp['started_at'] + timedelta(seconds=312),
                }
            )
            assert store.mark_pending(arm.user.id, 'live_mp', firestore_client=arm.client)
            clock = [1000.0]
            monkeypatch.setattr(parts, 'monotonic', lambda: clock[0])
            real_load = parts.Manifest.load_parts

            def slow_b_parts(self, uid_arg, keys, **kwargs):
                if self.conversation_id == card.id:
                    clock[0] += recording_intervals.CLAIM_HYDRATION_SECONDS + 1.0
                    deadline = kwargs.get('deadline') or parts.current_read_deadline()
                    assert deadline is not None
                    deadline.remaining()
                return real_load(self, uid_arg, keys, **kwargs)

            monkeypatch.setattr(parts.Manifest, 'load_parts', slow_b_parts)
            arm.coll.document('live').set(recording('live', start - timedelta(hours=3), 12))
        elif case == 'missing_part':
            card.collection(parts.COLLECTION).document(manifest.parts[0]).delete()
            arm.coll.document('live').set(recording('live', start - timedelta(hours=5), 12))
        else:
            monkeypatch.setattr(parts.Manifest, 'load_parts', Mock(side_effect=TimeoutError))
            arm.coll.document('live').set(recording('live', start - timedelta(hours=5), 12))
    transcript_pointer.clear_memo()
    assert store.mark_pending(arm.user.id, 'b', firestore_client=arm.client)
    result = await arm.run(monkeypatch)
    assert result['result'] == 'committed'
    if case in ('missing_part', 'timeout', 'deadline'):
        lease = arm.user.collection('conversation_v3_leases').document('builder').get().to_dict()
        assert not lease.get('v3_backoff_until') and lease['open_id'] == card.id
        assert set(lease[recording_intervals.RETRIES]) == {'b'}
        assert (
            timedelta(minutes=4)
            < lease[recording_intervals.RETRIES]['b'] - datetime.now(timezone.utc)
            <= timedelta(minutes=5)
        )
        assert source.get().get('v3_pending') and source.get().get('claims') == claims
        assert card.get().update_time == before.update_time
        assert complete(arm, 'live')['v3_recording_ids'] == ['live']
        if live_card_id:
            assert arm.coll.document(live_card_id).get().exists
        return
    after = store.decode_row(arm.user.id, card.get())
    assert after and [(s['id'], s['text']) for s in after['transcript_segments']] == [
        (s['id'], s['text']) for s in expected
    ]
    assert 'of a about the plan' not in str(result['prompts'])


def neighbor_and_sync(arm, **fields):
    """A running recording with a removed range, and a synced copy that holds those words and some of its own."""
    end = DAY + timedelta(seconds=94)
    neighbor = recording('neighbor', DAY, 14, v3_pending=False)
    neighbor['deleted_spans'] = [{'conversation_id': 'prior', 'start': DAY, 'end': end}]
    synced = recording('synced', DAY + timedelta(seconds=1), 18, sync_live_target=False, sync_content_revision=1)
    for i, line in enumerate(synced['transcript_segments']):
        line['speaker_id_scope'] = 'sync:device'
        if i < 12:
            line['text'] = neighbor['transcript_segments'][i]['text']
        else:
            line['text'] = f'This orchard has {i} green apple trees growing next to our house by the river bank'
    synced.update(v3_pending_since=datetime.now(timezone.utc), **fields)
    marker = arm.user.collection('deleted_conversations').document('prior')
    marker.set({'erases_voice_samples': True})
    for row in (neighbor, synced):
        arm.coll.document(row['id']).set(row)
    return arm.coll.document('neighbor'), arm.coll.document('synced'), marker


def quiet_service(monkeypatch):
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'key')
    model = Mock(side_effect=lambda _, messages: answer(messages, by=whole_prompt))
    monkeypatch.setattr(service.models, 'outline', model)
    monkeypatch.setattr(service.handoff, 'hand_off', AsyncMock(return_value='done'))
    monkeypatch.setattr(service, '_after_summaries', AsyncMock())
    monkeypatch.setattr(service, 'enqueue', Mock())
    return model


@pytest.mark.asyncio
@pytest.mark.parametrize('cut_moves', [False, True])
async def test_builder_commits_while_a_neighbor_is_still_recording(pair, monkeypatch, cut_moves):
    arm = pair.new
    quiet_service(monkeypatch)
    neighbor, synced, _ = neighbor_and_sync(arm)
    arm.coll.document('live').set(recording('live', DAY + timedelta(hours=5), 12))
    check = recording_intervals.check_builder_evidence

    def grows(*args):
        row = neighbor.get().to_dict()
        lines = row['transcript_segments']
        added = segment('neighbor', len(lines))
        update = {'transcript_segments': [*lines, added], 'finished_at': DAY + timedelta(seconds=added['end'])}
        if cut_moves:
            [cut] = row['deleted_spans']
            update['deleted_spans'] = [dict(cut, end=cut['end'] + timedelta(seconds=1))]
        neighbor.update(update)
        return check(*args)

    monkeypatch.setattr(recording_intervals, 'check_builder_evidence', grows)
    outcomes = []
    for _ in range(6):
        outcomes.append(await service.reconcile(arm.user.id, background=True))
        if outcomes[-1] == 'committed':
            break
    assert outcomes == (['raced'] * 6 if cut_moves else ['committed'])
    assert bool(synced.get().get('v3_pending')) == cut_moves
    if not cut_moves:
        assert complete(arm, 'live')['v3_recording_ids'] == ['live']
        card = store.decode_row(arm.user.id, arm.coll.document(arm.conversation_of('synced')).get())
        texts = [line['text'] for line in card['transcript_segments']]
        assert len(texts) == 6 and all('orchard' in text for text in texts)


@pytest.mark.asyncio
@pytest.mark.parametrize('other_work', [False, True])
async def test_synced_recording_with_its_own_cut_waits_for_evidence(pair, monkeypatch, other_work):
    arm = pair.new
    model = quiet_service(monkeypatch)
    own = {'conversation_id': 'own', 'start': DAY + timedelta(seconds=129), 'end': DAY + timedelta(seconds=135)}
    _, synced, marker = neighbor_and_sync(arm, deleted_spans=[own])
    if other_work:
        arm.coll.document('live').set(recording('live', DAY + timedelta(hours=5), 12))
    recovered = False
    get = type(marker).get

    def read(doc, *args, **kw):
        if doc == marker and not recovered:
            raise TimeoutError
        return get(doc, *args, **kw)

    monkeypatch.setattr(type(marker), 'get', read)
    before = synced.get().to_dict()
    outcome = await service.reconcile(arm.user.id, background=True)
    assert outcome == ('committed' if other_work else 'raced')
    assert synced.get().to_dict() == before
    assert 'of neighbor about the plan' not in str(model.call_args_list)
    if other_work:
        assert complete(arm, 'live')['v3_recording_ids'] == ['live']
        builder = arm.user.collection('conversation_v3_leases').document('builder')
        assert set(builder.get().get(recording_intervals.RETRIES)) == {'synced'}
        past = datetime.now(timezone.utc) - timedelta(seconds=1)
        builder.update({recording_intervals.RETRIES: {'synced': past}})
    recovered = True
    model.reset_mock()
    assert await service.reconcile(arm.user.id, background=True) == 'committed'
    assert not synced.get().get('v3_pending') and synced.get().get('claims')
    assert model.called and 'of neighbor about the plan' not in str(model.call_args_list)
