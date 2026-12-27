"""Exercise the socket boundary with committed Firestore writes and delayed replies."""

import asyncio
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.cloud.firestore import Client

from database import conversations as db
from routers.listen import transcripts
from tests.unit.test_audio_timeline_round3 import T0, UID, _processor, _v2_segment

pytestmark = pytest.mark.asyncio


@pytest.fixture
def session(monkeypatch):
    if os.environ.get('FIRESTORE_EMULATOR_HOST', '').rpartition(':')[0] not in ('127.0.0.1', 'localhost', '[::1]'):
        pytest.skip('requires a loopback Firestore emulator')
    client = Client(project='demo-listen-' + uuid4().hex[:12])
    rows = client.collection('users').document(UID).collection('conversations')
    for cid in ('first', 'next'):
        start = datetime.fromtimestamp(T0, timezone.utc)
        rows.document(cid).set(
            dict(
                id=cid,
                status='in_progress',
                created_at=start,
                started_at=start,
                finished_at=start,
                structured={},
                transcript_segments=[],
                audio_timeline={'version': 2},
            )
        )
    processor, sent = _processor(monkeypatch, client, current='first')
    processor.host.state.capture_timeline_v2 = True
    processor.cache.loader = processor._load_conversation
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda uid: None)

    async def call(fn, *args, **kwargs):
        if fn is db.sync_conversation_search_index_public:
            return
        if fn is db.get_conversation:
            return db.prepare_conversation_for_read(rows.document(args[1]).get().to_dict(), UID)
        assert fn is db.update_conversation_segments
        return fn(*args, **kwargs)

    processor.host.persistence.call = call
    yield processor, sent
    client.close()


async def test_late_write_preserves_current_words_for_translation(session, monkeypatch):
    processor, sent = session
    processor.host.state.current_conversation_id = 'next'
    await processor._process_v2_batches([_v2_segment('new', T0 + 2, T0 + 3, 'next', text='next')], [], {})
    await processor._process_v2_batches([_v2_segment('old', T0, T0 + 1, 'first')], [], {})
    assert len(sent) == 1
    processor.host.translation_language = 'es'
    processor.translation_lock = asyncio.Lock()
    monkeypatch.setattr(transcripts, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    assert await processor._on_translation_ready('new', 'siguiente', 'en', 'next')
    current = await processor._load_conversation('next')
    assert current['transcript_segments'][0]['translations'][0]['text'] == 'siguiente'
