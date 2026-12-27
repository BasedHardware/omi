"""A missing transcript can acquire real words, without closing the audio custody path."""

from datetime import timedelta

import pytest

from database import conversations_v3_source_fence, legal_holds
from database.conversation_disclosure import unavailable_card
from tests.unit.test_conversations_v3_claim_growth import UID, owners_import, path, strict  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, put_recording, put_source, reconcile_at, speech
from utils.conversations import home_step
from utils.conversations.home_titles import neutralize_minimum_title
from utils.conversations.v3 import policy, service, silent_finish, summary


def _source(strict, *, words=False):
    put_recording(strict, speech(2), status='completed', landed=T0)
    row = strict.rows[path('r')]
    row.update(
        private_cloud_sync_enabled=True,
        record_audio_closed=True,
        record_lane_owner='batch_live_v1',
        record_sealed_at=T0.timestamp() + 60,
        record_upload_revision=2,
        v3_transcript_unavailable=True,
        v3_transcript_unavailable_revision=2,
        v3_manual_end_requested=True,
        has_content=words,
    )
    if not words:
        row['transcript_segments'] = []
    return row


@pytest.fixture(autouse=True)
def no_generated_notes(monkeypatch):
    monkeypatch.setenv('HOME_STEP_PROJECTION', 'on')

    async def refused(*args, **kwargs):
        pytest.fail('unavailable or recovered speech must not order a model pass')

    monkeypatch.setattr(service, '_derive_outline', refused)


@pytest.mark.asyncio
@pytest.mark.parametrize('replaced', [False, True])
async def test_unavailable_card_is_usable_and_reversible(strict, monkeypatch, replaced):
    source = _source(strict)
    for _ in range(2):
        source['v3_pending'] = True
        assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
        (card,) = derived(strict)
        assert card['structured'] == {
            'title': 'Transcript unavailable',
            'overview': 'We couldn’t transcribe this recording.',
        }
        assert card['v3_transcript_unavailable_revision'] == 2 and card['v3_transcript_unavailable']
        assert card['manual_end'] and card['terminal_no_derived_effects']
        assert card['status'] == 'completed' and card['tile_state'] == 'done'
        assert not card['home_hidden'] and home_step.classify(card) == home_step.READY
        assert not summary.summary_eligible(card) and not policy.created_eligible(card)
        assert card['transcript_segments'] == [] and card['v3_recording_ids'] == ['r']
        assert not any(card.get(k) for k in ('v3_process_pending', 'v3_created_pending', 'v3_notes_written'))
        source = strict.rows[path('r')]
        assert unavailable_card(card, source)
        assert source['claims'] == [
            {'start': source['started_at'], 'end': source['finished_at'], 'conversation_id': card['id']}
        ]
        assert not any(source.get(k) for k in ('v3_audio_purge_pending', 'v3_manual_end', 'record_transcription_empty'))
    cid = card['id']
    if replaced:
        source.pop('v3_transcript_unavailable')
        source.pop('v3_transcript_unavailable_revision')
        source['record_upload_revision'] += 1
    source.update(transcript_segments=speech(2), has_content=True, v3_pending=True)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2)) == 'committed'
    (card,) = derived(strict)
    assert card['id'] == cid
    _check_recovered(card)


def _check_recovered(card):
    assert home_step.classify(card) == home_step.READY
    assert not card.get('v3_transcript_unavailable')
    assert not card.get('v3_transcript_unavailable_revision')
    assert not any('_v3_recovery_zone' in line for line in card['transcript_segments'])
    assert card['status'] == 'completed' and card['tile_state'] == 'done'
    assert not card.get('home_hidden') and not card.get('discarded')
    assert [s['text'] for s in card['transcript_segments']] == [s['text'] for s in speech(2)]
    assert card['structured']['title'] == ' '.join(['word'] * 7)
    assert card['terminal_no_derived_effects'] and not policy.created_eligible(card)
    assert card['structured'].get('overview') != 'We couldn’t transcribe this recording.'
    assert not any(card.get(k) for k in ('v3_process_pending', 'v3_created_pending', 'v3_notes_written'))


@pytest.mark.asyncio
async def test_existing_text_is_kept_without_ordering_notes(strict, monkeypatch):
    _source(strict, words=True)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (card,) = derived(strict)
    _check_recovered(card)


def test_unavailable_card_needs_exact_seal_and_intact_custody(strict):
    source = _source(strict)
    for key, value in {
        'v3_transcript_unavailable': False,
        policy.NATIVE_MANUAL_READY: 2,
        'finished_at': T0,
        'v3_transcript_unavailable_revision': 1,
        'record_audio_closed': False,
        'record_upload_sessions': ['live'],
        'record_upload_failed': True,
        'uses_custom_stt': True,
        'summary_output_present': True,
        'data_protection_level': 'private',
        'record_audio_partial': True,
        'record_sealed_at': None,
        'record_upload_revision': True,
        'private_cloud_sync_enabled': False,
        'record_lane_owner': 'batch_sync_v1',
        'deleted': True,
        'deleted_spans': [1],
        'is_locked': True,
        'discarded': True,
        'legal_hold': True,
        'pre_pairing_quarantined': True,
        'pre_pairing_quarantine_hold': True,
        'has_content': True,
        'retained_without_transcription_at': T0,
        'record_transcription_empty': {'outcome': 'silent'},
    }.items():
        assert not silent_finish.rows_for_sources('u', {'r': {**source, key: value}}, {}, []), key
    assert not silent_finish.rows_for_sources('u', {'r': source}, {}, [{'v3_recording_ids': ['r']}])
    # An old handler's manual stamp cannot change missing proof into a confirmed silent card.
    mixed = {**source, 'v3_manual_end': True, 'record_projection_revision': 2}
    assert not silent_finish.rows_for_sources('u', {'r': mixed}, {}, [])
    source.update(
        data_protection_level='enhanced',
        v3_manual_end_requested=False,
        finalization_job_id='job',
        finalization_revision=1,
        v3_native_manual_stop={'job_id': 'job', 'revision': 1, 'finished_at': source['finished_at']},
    )
    (native,) = silent_finish.rows_for_sources('u', {'r': source}, {}, [])
    assert policy.NATIVE_MANUAL_BINDING not in native and native['data_protection_level'] == 'enhanced'
    source['_v3_fence'] = conversations_v3_source_fence.source_fence(source)
    assert not conversations_v3_source_fence.speech_moved(source, {**source, 'transcript_segments': speech(2)})


@pytest.mark.asyncio
@pytest.mark.parametrize('words', [False, True])
async def test_unavailable_hold_and_delete_win(strict, monkeypatch, words):
    _source(strict, words=words)
    strict.rows['legal_holds', UID] = {'active': True, 'schema_version': 'legal_hold.v1', 'issuer': 'admin'}
    with pytest.raises(legal_holds.LegalHoldActive):
        await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1))
    assert not derived(strict)
    strict.rows.pop(('legal_holds', UID))
    strict.rows['users', UID, 'deleted_conversations', 'r'] = {'deleted': True}
    result = await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1))
    assert result == 'blocked'
    assert not derived(strict)


@pytest.mark.asyncio
async def test_unavailable_preserves_preexisting_card_and_edits(strict, monkeypatch):
    _source(strict, words=True)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (card,) = derived(strict)
    cid = card['id']
    card['structured'] = {'title': 'Custom', 'overview': 'Existing notes'}
    card.update(user_title='Custom', title_locked=True, user_overview='Existing notes', v3_notes_written=True)
    strict.rows[path('r')]['v3_pending'] = True
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2)) == 'committed'
    (shown,) = derived(strict)
    assert shown['id'] == cid
    for key in ('title', 'overview'):
        assert shown['structured'][key] == card['structured'][key]
    assert shown.get('v3_notes_written')
    assert shown['transcript_segments'] == card['transcript_segments']
    assert not shown.get('v3_process_pending')


@pytest.mark.asyncio
async def test_unavailable_never_replaces_saved_lines_when_source_has_none(strict, monkeypatch):
    _source(strict, words=True)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (card,) = derived(strict)
    strict.rows[path('r')].update(transcript_segments=[], has_content=False, v3_pending=True)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2)) == 'committed'
    (shown,) = derived(strict)
    assert shown['id'] == card['id']
    assert shown['transcript_segments'] == card['transcript_segments']
    assert not shown.get('v3_transcript_unavailable')


@pytest.mark.asyncio
@pytest.mark.parametrize('words', ['Hello', 'New words', 'Here are seven words for this case. Then eight.'])
async def test_unavailable_one_short_line_stays_visible(strict, monkeypatch, words):
    source = _source(strict, words=True)
    source['transcript_segments'] = [{**speech(1)[0], 'text': words, 'end': 10}]
    source['finished_at'] = T0 + timedelta(seconds=10)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (shown,) = derived(strict)
    assert home_step.classify(shown) == home_step.READY
    assert not shown['home_hidden'] and not shown.get('discarded')
    assert shown['transcript_segments'][0]['text'] == words
    assert shown['structured']['title'].startswith('Recording · ')
    assert home_step.classify(neutralize_minimum_title(shown)) == home_step.READY
    assert shown['tile_state'] == 'done'
    assert not shown.get('v3_process_pending')


@pytest.mark.asyncio
async def test_recovered_speech_does_not_merge_into_a_nearby_upload(strict, monkeypatch):
    _source(strict)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (prior,) = derived(strict)
    strict.rows[path('r')].update(transcript_segments=speech(2), has_content=True, v3_pending=True)
    put_source(strict, 'next', T0 + timedelta(seconds=65), speech(2), status='completed', landed=T0, level='standard')
    other = strict.rows[path('next')]
    other.update(
        {
            k: v
            for k, v in strict.rows[path('r')].items()
            if k.startswith(('record_', 'v3_transcript_unavailable', 'private_cloud'))
        }
    )
    other.update(v3_manual_end_requested=True, has_content=True)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2)) == 'committed'
    first, second = derived(strict)
    assert first['id'] == prior['id']
    assert first['v3_recording_ids'] == ['r']
    assert second['v3_recording_ids'] == ['next']
    for row in first, second:
        _check_recovered(row)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'spans',
    [[(10.25, 13.75)], [(4, 9)], [(4, 6)], [(6, 9)], [(0, 14)], [(4, 6.2)], [(2, 4), (10, 13)]],
)
async def test_late_words_reuse_the_notice_and_its_audio_on_requeue(strict, monkeypatch, spans):
    source = _source(strict)
    source['finished_at'] = T0 + timedelta(seconds=6)
    source['audio_files'] = [dict(id='saved', started_at=T0, duration=15, chunk_timestamps=[T0.timestamp()])]
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (prior,) = derived(strict)
    source = strict.rows[path('r')]
    source.pop('v3_transcript_unavailable')
    source.pop('v3_transcript_unavailable_revision')
    words = [dict(line, start=a, end=b) for line, (a, b) in zip(speech(len(spans)), spans)]
    source.update(
        record_upload_revision=2 if spans[-1][1] == 6.2 else 3,
        finished_at=T0 + timedelta(seconds=6.2 if spans[-1][1] == 6.2 else 15),
        transcript_segments=words,
        has_content=True,
    )
    # no_generated_notes rejects even one model call, including on a second queue delivery.
    for attempt in range(2):
        strict.rows[path('r')]['v3_pending'] = True
        assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2 + attempt)) == 'committed'
        (card,) = derived(strict)
        assert card['id'] == prior['id'] and not card.get('v3_transcript_unavailable')
        assert [line['text'].strip() for line in card['transcript_segments']] == [
            line['text'].strip() for line in words
        ]
        claims = strict.rows[path('r')]['claims']
        assert {claim['conversation_id'] for claim in claims} == {card['id']}
        assert min(c['start'] for c in claims) == T0
        assert max(c['end'] for c in claims) >= T0 + timedelta(seconds=spans[-1][1])
        pieces = card['recording_pieces']
        assert {piece['recording_id'] for piece in pieces} == {'r'}
        assert min(piece['start'] for piece in pieces) == 0
        assert max(piece['end'] for piece in pieces) >= spans[-1][1]
        ordered = sorted((p['start'], p['end']) for p in pieces)
        assert all(a[1] <= b[0] for a, b in zip(ordered, ordered[1:]))
        for left, right in [(0, 6), *spans]:
            covered = sum(max(0, min(right, end) - max(left, start)) for start, end in ordered)
            assert covered == pytest.approx(right - left)
        edits = {'title': 'Custom', 'overview': 'Existing notes'}
        if attempt:
            assert all(card['structured'][key] == value for key, value in edits.items())
            assert card.get('v3_notes_written')
        else:
            saved = strict.rows[path(card['id'])]
            saved['structured'].update(edits)
            saved.update(user_title='Custom', title_locked=True, user_overview='Existing notes', v3_notes_written=True)


@pytest.mark.asyncio
async def test_unavailable_claim_preserves_playable_audio(strict, monkeypatch):
    source = _source(strict)
    source['audio_files'] = [
        {
            'id': 'saved',
            'started_at': T0 - timedelta(seconds=2),
            'duration': 200,
            'chunk_timestamps': [T0.timestamp() - 2],
        }
    ]
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (card,) = derived(strict)
    (alias,) = card['audio_files']
    assert alias['recording_file_id'] == 'saved' and alias['recording_id'] == 'r'
    assert card['recording_pieces'] == [{'recording_id': 'r', 'audio_file_id': 'saved', 'start': 2.0, 'end': 60.0}]


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['silent', 'unavailable', 'audio'])
async def test_new_seal_or_late_audio_reuses_the_only_notice(strict, monkeypatch, change):
    _source(strict)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (old,) = derived(strict)
    source = strict.rows[path('r')]
    if change == 'audio':
        source['audio_files'] = [dict(id='saved', started_at=T0, duration=3, chunk_timestamps=[T0.timestamp()])]
    else:
        source.update(record_upload_revision=3, record_sealed_at=T0.timestamp() + 90)
        if change == 'silent':
            source.pop('v3_transcript_unavailable')
            source.pop('v3_transcript_unavailable_revision')
            source.update(v3_manual_end=True, v3_manual_finish_empty=True)
        else:
            source['v3_transcript_unavailable_revision'] = 3
    for _ in range(2):
        strict.rows[path('r')]['v3_pending'] = True
        assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2)) == 'committed'
        (card,) = derived(strict)
        assert old['id'] == card['id']
        if change == 'silent':
            assert card['structured']['title'] == 'No speech detected'
            assert 'v3_transcript_unavailable' not in card
            assert 'v3_transcript_unavailable_revision' not in card
        else:
            assert unavailable_card(card, strict.rows[path('r')])
            if change == 'audio':
                assert card['recording_pieces'][0]['audio_file_id'] == 'saved'


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['straddling', 'after', 'earlier', 'new_file'])
async def test_notice_recovery_at_rounded_capture_edge(strict, monkeypatch, case):
    source = _source(strict)
    source.update(
        finished_at=T0 + timedelta(seconds=6),
        audio_files=[dict(id='original', started_at=T0, duration=6, chunk_timestamps=[T0.timestamp()])],
    )
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (prior,) = derived(strict)
    source = strict.rows[path('r')]
    source.pop('v3_transcript_unavailable')
    source.pop('v3_transcript_unavailable_revision')
    earlier = case == 'earlier'
    offset = 5 if earlier else 0
    start = 2 if earlier else 7 if case == 'after' else 4
    source.update(
        started_at=T0 - timedelta(seconds=offset),
        finished_at=T0 + timedelta(seconds=9),
        audio_files=[
            dict(
                id='new' if case == 'new_file' else 'original',
                started_at=T0,
                duration=9,
                chunk_timestamps=[T0.timestamp()],
            )
        ],
        transcript_segments=[dict(speech(1)[0], start=start, end=9.000001 + offset)],
        has_content=True,
    )
    for i in range(2):
        strict.rows[path('r')]['v3_pending'] = True
        assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2 + i)) == 'committed'
        (card,) = derived(strict)
        assert card['id'] == prior['id'] and not card.get('v3_transcript_unavailable')
        assert card['finished_at'] == T0 + timedelta(seconds=9)
        assert card['started_at'] == T0 - timedelta(seconds=3 if earlier else 0)
        (line,) = card['transcript_segments']
        assert card['started_at'] + timedelta(seconds=line['end']) == card['finished_at']
        pieces = sorted((p['start'], p['end']) for p in card['recording_pieces'])
        assert pieces[0][0] == 0 and pieces[-1][1] == 9
        assert sum(b - a for a, b in pieces) == pytest.approx(8 if case == 'after' else 9)
        if case == 'after':
            assert pieces == [(0, 6), (7, 9)]  # The pause belongs to neither claim.


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['gap', 'end', 'cap'])
async def test_recovery_respects_planned_breaks_on_replay(strict, monkeypatch, case):
    source = _source(strict)
    source['finished_at'] = T0 + timedelta(seconds=6)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (prior,) = derived(strict)
    source = strict.rows[path('r')]
    source.pop('v3_transcript_unavailable')
    source.pop('v3_transcript_unavailable_revision')
    if case == 'end':
        monkeypatch.setattr(service.manual_cuts, 'enabled', lambda uid: True)
        monkeypatch.setattr(service.manual_cuts, 'load', lambda uid, eligible: [T0 + timedelta(seconds=300)])
    if case == 'cap':
        words = speech(180, step=60)
    else:
        second = 400 if case == 'end' else 2700
        words = [dict(speech(2)[0], start=4, end=5), dict(speech(2)[1], start=second, end=second + 10)]
    source.update(finished_at=T0 + timedelta(seconds=words[-1]['end']), transcript_segments=words, has_content=True)
    for i in range(2):
        strict.rows[path('r')]['v3_pending'] = True
        assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2 + i)) == 'committed'
        first, second_card = derived(strict)
        assert first['id'] == prior['id'] and second_card['id'] != prior['id']
        assert first['finished_at'] <= second_card['started_at']
        assert all(c['finished_at'] - c['started_at'] <= timedelta(hours=2) for c in (first, second_card))
        assert sum(len(c['transcript_segments']) for c in (first, second_card)) == len(words)
        if case != 'cap':
            assert first['finished_at'] == T0 + timedelta(seconds=6)
            assert second_card['started_at'] == T0 + timedelta(seconds=second)


@pytest.mark.asyncio
async def test_deleted_notice_rejects_late_words_crossing_the_cut(strict, monkeypatch):
    from tests.unit.fixtures.card_cut import cut_card

    source = _source(strict)
    source['finished_at'] = T0 + timedelta(seconds=6)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (prior,) = derived(strict)
    cut_card(UID, prior, firestore_client=strict)
    prior['deleted'] = True
    strict.rows['users', UID, 'deleted_conversations', prior['id']] = {'deleted': True}
    source = strict.rows[path('r')]
    assert source['deleted_spans'] and not source['claims']
    source.pop('v3_transcript_unavailable')
    source.pop('v3_transcript_unavailable_revision')
    source.update(
        finished_at=T0 + timedelta(seconds=9),
        transcript_segments=[dict(speech(1)[0], start=4, end=9)],
        has_content=True,
        v3_pending=True,
    )
    await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2))
    assert not derived(strict)
    assert not strict.rows[path('r')]['claims']


@pytest.mark.asyncio
async def test_second_overlapping_extension_keeps_the_recovered_card(strict, monkeypatch):
    source = _source(strict)
    source['finished_at'] = T0 + timedelta(seconds=6)
    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (prior,) = derived(strict)
    source = strict.rows[path('r')]
    source.pop('v3_transcript_unavailable')
    source.pop('v3_transcript_unavailable_revision')
    words = [dict(speech(2)[0], start=4, end=9), dict(speech(2)[1], start=8, end=12, text='These are further words.')]
    for i, end in enumerate((9, 12, 12)):
        strict.rows[path('r')].update(
            finished_at=T0 + timedelta(seconds=end),
            transcript_segments=words[: i + 1],
            has_content=True,
            v3_pending=True,
        )
        assert await reconcile_at(strict, monkeypatch, T0 + timedelta(days=2 + i)) == 'committed'
        (shown,) = derived(strict)
        assert shown['id'] == prior['id'] and shown['finished_at'] == T0 + timedelta(seconds=end)
        assert [s['id'] for s in shown['transcript_segments']] == [s['id'] for s in words[: i + 1]]
