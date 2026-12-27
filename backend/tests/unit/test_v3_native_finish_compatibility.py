"""Legacy worker outcomes from TestFinishSwitch, followed by a later publication on the same audio."""

import json
import zlib
from copy import deepcopy
from datetime import timedelta

import pytest
from fastapi import HTTPException

from database.conversations_v3 import _audio_purge_due
from tests.unit.fixtures.card_cut import cut_card
from tests.unit.test_conversations_v3_claim_growth import UID, owners_import, path, strict  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, reconcile_at, speech
from tests.unit.test_recording_reader_visibility import UID as reader_uid, routes, store  # noqa: F401
from utils.conversations.v3 import outline, service


def _source(terminal):
    stop = dict(finished_at=T0 + timedelta(seconds=6), job_id='job', revision=1)
    row = dict(
        id='recording',
        recording=True,
        source='omi',
        status='completed',
        has_content=False,
        started_at=T0,
        created_at=T0,
        finished_at=stop['finished_at'],
        transcript_segments=[],
        record_audio_closed=True,
        record_lane_owner='batch_live_v1',
        record_upload_revision=1,
        private_cloud_sync_enabled=True,
        data_protection_level='standard',
        record_sealed_at=T0.timestamp() + 60,
        finalization_job_id='job',
        finalization_revision=1,
        v3_manual_end_requested=True,
        v3_native_manual_stop=stop,
        audio_files=[dict(id='shared', started_at=T0, duration=2710, chunk_timestamps=[T0.timestamp()])],
    )
    if not terminal:
        row.update(
            v3_manual_end=True,
            v3_pending=True,
            v3_native_manual_ready_revision=1,
            record_projection_revision=1,
            v3_native_manual_ready_proof=dict(intent=stop, seal=row['record_sealed_at']),
            record_transcription_empty=dict(
                version=1,
                projection_revision=1,
                pending_generation=[None, None],
                spans=[dict(start=T0.timestamp(), end=T0.timestamp() + 6)],
            ),
        )
    return row


def _read(store, source, cards):
    for row in [source, *cards]:
        wire = deepcopy(row)
        wire['transcript_segments'] = zlib.compress(json.dumps(row['transcript_segments'], default=str).encode())
        wire['transcript_segments_compressed'] = True
        store._rows[row['id']] = wire
    for card in cards:
        cid = card['id']
        if card.get('deleted'):
            store.tombstones.add(cid)
            with pytest.raises(HTTPException) as gone:
                routes.get_conversation_by_id(cid, None, None, reader_uid)
            assert gone.value.status_code == 404
            continue
        detail = routes.get_conversation_by_id(cid, None, None, reader_uid)
        assert detail['id'] == cid
        listed = routes.conversations_db.prepare_listed_conversation(deepcopy(store._rows[cid]), reader_uid)
        for response in [detail, listed]:
            assert [s['text'] for s in response['transcript_segments']] == [
                s['text'] for s in card['transcript_segments']
            ]
            if not card['transcript_segments']:
                assert response['structured']['title'] == 'No speech detected'


@pytest.mark.asyncio
@pytest.mark.parametrize('terminal,removed', [(False, 0), (False, 1), (True, 0)])
async def test_native_finish_off(strict, store, monkeypatch, terminal, removed):
    async def cheap(uid, key, token, group, *args, **kwargs):
        return outline.fallback(group), {}

    monkeypatch.setattr(service, '_derive_outline', cheap)
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    key = path('recording')
    strict.rows[key] = _source(terminal)
    if not terminal:
        await reconcile_at(strict, monkeypatch, T0 + timedelta(days=1))
    first = derived(strict)
    assert len(first) == int(not terminal)
    _read(store, strict.rows[key], first)
    late = _source(True)
    end = T0 + timedelta(seconds=2710)
    late.update(
        claims=strict.rows[key].get('claims', []),
        has_content=True,
        finished_at=end,
        record_projection_revision=1,
        v3_speech_landed_at=T0 + timedelta(hours=1),
        transcript_segments=[dict(speech(1)[0], start=2700, end=2710, text='Batch words.')],
    )
    late['v3_native_manual_stop']['finished_at'] = end
    strict.rows[key] = late
    expected = [(2700, 2710)] if terminal else [(0, 6), (2700, 2710)]
    for day in [2, 3]:
        strict.rows[key]['v3_pending'] = True
        await reconcile_at(strict, monkeypatch, T0 + timedelta(days=day))
        cards = sorted(derived(strict), key=lambda c: c['started_at'])
        source = strict.rows[key]
        assert len(cards) == len(expected)
        assert [s['text'] for c in cards for s in c['transcript_segments']] == ['Batch words.']
        assert sorted((c['start'], c['end'], c['conversation_id']) for c in source['claims']) == [
            (T0 + timedelta(seconds=a), T0 + timedelta(seconds=b), card['id']) for (a, b), card in zip(expected, cards)
        ]
        assert not _audio_purge_due(source)
        _read(store, source, cards)
    gone = cards[removed]
    cut_card(UID, gone, firestore_client=strict)
    gone['deleted'] = True
    source = strict.rows[key]
    assert [c['conversation_id'] for c in source['claims']] == [c['id'] for c in cards if not c.get('deleted')]
    assert _audio_purge_due(source) == terminal
    _read(store, source, cards)
