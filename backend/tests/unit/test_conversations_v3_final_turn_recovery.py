"""A final transcript must still trigger the normal notes recovery after a failed upload."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3_processing as writers
from tests.unit.test_conversations_v3_equal_final_turn import (
    REAL_PREPARE,
    UID,
    derived,
    owners_import,
    path,
    planner,
    production_loader,
    reconcile_at,
    replace_record,
    segment,
    store,
    strict,
)
from utils.conversations import home_step


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'state', ['upload', 'dead_letter', 'outline', 'processing', 'attempts_exhausted', 'missing_notes']
)
async def test_matching_final_restarts_notes_after_failure(strict, monkeypatch, state):
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', REAL_PREPARE)
    loader = production_loader(strict, monkeypatch)
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=7)
    end = start + timedelta(seconds=65)
    text = 'Please read the short list slowly and check the numbers before you leave today'.split()
    original = dict(
        id='live',
        started_at=start,
        finished_at=end,
        recording=True,
        source='omi',
        language='en',
        data_protection_level='standard',
        v3_manual_end=True,
        v3_pending=True,
        v3_pending_since=end,
        record_lane_owner='batch_live_v1',
        sync_live_target=True,
        status='completed',
        sync_batch_session_id='bss_' + 'a' * 64,
        sync_batch_session_revision=2,
        sync_content_revision=1,
        record_audio_closed=False,
        private_cloud_sync_enabled=True,
        has_content=True,
        audio_files=[dict(id='file', duration=65)],
        transcript_segments=[segment(0, 20, 34.9, text[:10]), segment(1, 35.1, 50, text[10:])],
    )
    if state == 'dead_letter':
        original.update(finalization_status='dead_letter')
    else:
        original.update(record_upload_failed=True, record_upload_failed_at=end.timestamp())

    def write(row):
        strict.rows[path('live')] = REAL_PREPARE(row, UID, 'standard', allow_offload=False)

    def read(raw):
        return store.conversations.prepare_conversation_for_read(deepcopy(raw), UID)

    write(original)
    await reconcile_at(strict, monkeypatch, end + timedelta(minutes=1), loader=loader)
    (first,) = derived(strict)
    assert first['manual_end'] and first['v3_process_failure_reason'] == 'transcription'
    assert home_step.classify(read(first)) == home_step.FAILED
    assert not first.get('v3_process_pending') and not first.get('v3_notes_written')
    assert planner.word_count(read(first)['transcript_segments']) == 14
    if state in ('outline', 'processing', 'attempts_exhausted'):
        first.update(writers.failure_patch(reason=state))
    if state == 'attempts_exhausted':
        first.update(v3_process_attempts=2)
    if state == 'missing_notes':
        first.update(
            tile_state='done', v3_process_failed=False, v3_process_failure_reason=None, summary_retryable=False
        )
    strict.rows[path(first['id'])] = first
    source = read(strict.rows[path('live')])
    source.update(
        record_upload_failed=False,
        finalization_status='completed',
        record_audio_closed=True,
        record_sealed_at=end.timestamp() + 80,
        record_admitted_at=end.timestamp() + 80,
    )
    final = segment(2, 20.1, 49.86, text)
    final['provider_speaker'] = dict(id=0, scope=final['speaker_id_scope'], provider='parakeet', timing_store='batch')
    landed, _ = replace_record(
        source,
        dict(id='live', started_at=start, transcript_segments=[final]),
        dict(start=start.timestamp(), end=end.timestamp()),
    )
    landed.update(record_units_landed_seal_at=landed['record_sealed_at'])
    write(landed)
    for turn in range(3):
        strict.rows[path('live')].update(v3_pending=True, v3_pending_since=end + timedelta(minutes=turn + 1))
        await reconcile_at(strict, monkeypatch, end + timedelta(minutes=turn + 2), loader=loader)
        (saved,) = derived(strict)
        card = read(saved)
        assert saved['id'] == first['id']
        assert planner.word_count(card['transcript_segments']) == 28
        assert home_step.classify(card) == home_step.WRITING_NOTES
        assert saved['v3_process_pending'] and saved['sync_content_revision'] == 2
        assert not strict.rows[path('live')].get('v3_pending')
    token = store.leases.acquire(UID, 'summary-' + card['id'], firestore_client=strict)
    assert writers.begin_processing(UID, card, token, firestore_client=strict) is True
    (claimed,) = derived(strict)
    assert not claimed.get('v3_process_failed') and not claimed.get('v3_process_failure_reason')
