"""Exercise notes with real card writes and synthetic source and model data."""

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import fakeredis
import pytest
from fastapi import BackgroundTasks

from database import _client, processing_attention as attention, redis_db
from models.structured import Structured
from routers import conversations as router, pending_work
from tests.unit import test_held_local_replay as replay
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreSnapshot, _field_mask
from tests.unit.test_summary_auto_retry import CONV_PATH, UID, database, dead_letter
from utils.conversations import media_disclosure as media, process_conversation as processor
from utils.conversations import summary_auto_retry as sweep
from utils.conversations.v3 import processing, service

AT = datetime.now(timezone.utc) - timedelta(hours=2)
END = AT + timedelta(seconds=8)
SOURCE = (*CONV_PATH[:-1], 'source')
TEXT = 'We will meet at the park on Friday and walk along the river before stopping at the market for some lunch.'
LINE = {'id': 'one', 'is_user': False, 'text': TEXT, 'start': 0.0, 'end': 4.0, 'speaker': 'SPEAKER_00'}
CLAIM = {'conversation_id': 'c1', 'start': AT, 'end': END}


def rejoin(monkeypatch):
    batch = replay._FakeBatchStore()
    batch.seed_job('held', replay._live_job(UID, capture_at=AT.timestamp(), conversation_id='source'))
    batch.conversations.seed(
        UID,
        'source',
        dict(
            recording=True,
            status='completed',
            started_at=AT,
            finished_at=END,
            structured={'title': ''},
            transcript_segments=[LINE],
            home_list_visible=False,
            discarded=False,
            is_locked=False,
        ),
    )
    client = replay._make_client(
        monkeypatch,
        uid_box=[UID],
        store=batch,
        artifacts=replay._FakeArtifacts({}),
        conv_store=batch.conversations,
        invalidated=[],
    )
    response = client.post(
        '/v2/sync-local-files/held-audio/commit',
        json={
            'segment_ids': ['held'],
            'client_session_id': 'session',
            'segments': [{'text': 'outside the card', 'start': 10.0, 'end': 12.0}],
        },
    )
    assert response.status_code == 200, response.text
    source = batch.conversations.get(UID, 'source')
    assert source['recording'] is False
    assert any('outside' in line['text'] for line in source['transcript_segments'])
    # Replays now refuse claimed targets; attach the historical claim after replay so
    # owner-notes tests keep covering pre-existing rejoined recordings.
    source['claims'] = [CLAIM]
    return source


@pytest.fixture
def notes(monkeypatch, database):
    with monkeypatch.context() as replay_patches:
        database.rows[SOURCE] = rejoin(replay_patches)

    # The strict client knows the marker masks. Add the recording mask for paired source reads.
    get_all = database.get_all

    def batch_get(refs, *, field_paths=None, **kwargs):
        if field_paths != media._SOURCE_FIELDS:
            return get_all(refs, field_paths=field_paths, **kwargs)
        snapshots = []
        for ref in refs:
            source = database.rows.get(ref.path)
            snap = StrictFirestoreSnapshot(source and _field_mask(source, field_paths))
            snap.reference = ref
            snapshots.append(snap)
        return snapshots

    monkeypatch.setattr(database, 'get_all', batch_get)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', AT, raising=False)
    # Leases, readers and writers use the same Firestore and Redis state.
    monkeypatch.setattr(_client, '_firestore_client', database)
    cache = fakeredis.FakeRedis()
    cache.set(f'user:{UID}:data_protection_level', 'enhanced')
    monkeypatch.setattr(redis_db, 'r', cache)
    monkeypatch.setattr(redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', cache)
    monkeypatch.setattr(router.v3_first_open, 'note', Mock())
    database.rows[CONV_PATH] = dict(
        id='c1',
        v3_recording_ids=['source'],
        v3_derived=True,
        has_photos=False,
        status='processing',
        sync_content_revision=1,
        created_at=AT,
        started_at=AT,
        finished_at=END,
        transcript_segments=[deepcopy(LINE)],
        structured={'title': 'Plan', 'overview': ''},
        kind='conversation',
        v3_process_pending=True,
        tile_state='writing',
    )
    row = database.rows[CONV_PATH]
    row['transcript_segments'].append(dict(LINE, id='last', text='Return by noon.', start=6.0, end=8.0))
    monkeypatch.setattr(processor, '_enrich_meeting_context', lambda *a: None)
    monkeypatch.setattr(processor, 'resolve_speakers_for_processing', lambda *a, **kw: False)
    generate = Mock(return_value=(Structured(title='Outing', overview='Meet for lunch.'), False))
    monkeypatch.setattr(processor, '_get_structured', generate)
    run = partial(processor.process_conversation, defer_derived_effects=True)
    monkeypatch.setattr(processor, 'process_conversation', run)
    monkeypatch.setattr(router, 'process_conversation', run)
    return generate


def opened():
    tasks = BackgroundTasks()
    request = SimpleNamespace(headers={'X-Omi-Recording-Detail': '1', 'X-App-Platform': 'ios'}, query_params={})
    shown = router.get_conversation_by_id('c1', None, None, UID, request=request, background_tasks=tasks)
    asyncio.run(tasks())
    return shown


@pytest.mark.parametrize('deleted', [False, True])
def test_open_runs_notes(database, notes, monkeypatch, deleted):
    router.v3_unopened.defer(database.rows[CONV_PATH])
    enqueue = Mock()
    monkeypatch.setattr(router.v3_unopened.triggers, 'enqueue_summary', enqueue)
    if deleted:
        database.rows[SOURCE]['deleted_spans'] = [dict(start=AT, end=AT + timedelta(seconds=4))]
    shown = opened()
    if deleted:
        assert [line['text'] for line in shown['transcript_segments']] == ['Return by noon.']
        enqueue.assert_not_called()
        assert database.rows[CONV_PATH]['v3_unopened']
        notes.assert_not_called()
        return
    assert shown['tile_state'] == 'writing'
    enqueue.assert_called_once()
    assert not database.rows[CONV_PATH]['v3_unopened'] and database.rows[CONV_PATH]['v3_process_pending']
    assert asyncio.run(service.summarise(UID, 'c1')) == 'done'
    saved = database.rows[CONV_PATH]
    assert saved['structured']['overview'] == 'Meet for lunch.'
    assert saved['v3_notes_written'] and not saved['v3_process_pending']
    assert saved['summary_covers_through'] == END
    check_input(notes)


def check_input(notes, *late):
    notes.assert_called_once()
    assert [line.text for line in notes.call_args.args[2].transcript_segments] == [TEXT, *late, 'Return by noon.']


def test_rewrite_uses_only_card_words(database, notes, monkeypatch):
    row = database.rows[CONV_PATH]
    row.update(v3_notes_written=True, summary_covers_through=None, sync_content_revision=2, v3_rewrites=1)
    row['structured']['overview'] = 'Earlier notes.'
    row['transcript_segments'].insert(1, dict(LINE, id='late', text='Bring a map.', start=4.0, end=5.0))
    tail = Mock()
    monkeypatch.setattr(service.live_tail, 'for_conversation', tail)
    assert asyncio.run(service.summarise(UID, 'c1')) == 'done'
    check_input(notes, 'Bring a map.')
    tail.assert_not_called()
    saved = database.rows[CONV_PATH]
    assert saved['structured']['overview'] == 'Meet for lunch.'
    assert saved['summary_covers_through'] == END


@pytest.mark.parametrize(
    'change',
    [
        dict(is_locked=True),
        dict(deleted=True),
        dict(v3_audio_erased=True),
        dict(v3_audio_purge_pending=True),
        dict(v3_claims_transferred_to='successor'),
        dict(owner_uid='other'),
        dict(claims=[dict(CLAIM, conversation_id='other')]),
        dict(deleted_spans=[dict(start=AT, end=AT + timedelta(seconds=4))]),
        dict(
            claims=[
                dict(CLAIM, end=AT + timedelta(seconds=4)),
                dict(CLAIM, conversation_id='other', start=AT + timedelta(seconds=4)),
            ]
        ),
    ],
)
def test_unavailable_source(database, notes, change):
    database.rows[SOURCE].update(change)
    assert asyncio.run(service.summarise(UID, 'c1')) == 'done'
    notes.assert_not_called()
    saved = database.rows[CONV_PATH]
    assert not saved['v3_process_pending'] and not saved.get('v3_notes_written')
    assert not saved['structured']['overview']


def test_outside_card(database, notes):
    database.rows[CONV_PATH]['transcript_segments'].append(dict(LINE, id='later', text='Later.', start=10.0, end=12.0))
    asyncio.run(service.summarise(UID, 'c1'))
    notes.assert_not_called()


@pytest.mark.parametrize('action', ['reprocess', 'attention', 'auto'])
def test_reprocess(database, notes, monkeypatch, action):
    row = database.rows[CONV_PATH]
    row.update(
        status='completed',
        v3_process_pending=False,
        tile_state='failed',
        v3_process_failed=True,
        summary_retryable=True,
    )
    monkeypatch.setattr(processing, 'enqueue', Mock())
    external = Mock(wraps=processing.run_external)
    monkeypatch.setattr(processing, 'run_external', external)
    if action == 'reprocess':
        router._prepare_reprocess('c1', None, None, None, UID, None, BackgroundTasks(), 42)()
    else:
        item = dead_letter(database, now=AT)
        if action == 'auto':
            outcome, op, item = sweep._claim_one(UID, 'c1')
            assert outcome == 'claimed'
            assert sweep._run_one(UID, item, op, pending_work.run_claimed_retry)[0] == 'succeeded'
        else:
            op, owned = attention.claim(UID, 'c1', item)
            assert owned
            pending_work.run_claimed_retry(UID, item, op, BackgroundTasks())
        assert op['state'] == 'succeeded'
    external.assert_called_once()
    check_input(notes)
    assert database.rows[CONV_PATH]['structured']['overview'] == 'Meet for lunch.'


@pytest.mark.parametrize('change', [None, dict(claims=[]), dict(deleted_spans=[dict(start=AT, end=END)])])
def test_changed_during_generation(database, notes, change):
    def change_source(*args, **kwargs):
        if change is None:
            database.rows.pop(SOURCE)
        else:
            database.rows[SOURCE].update(change)
        return notes.return_value

    notes.side_effect = change_source
    with pytest.raises(media.ProcessingPersistenceFenced, match=media.PIECE_DELETED):
        asyncio.run(service.summarise(UID, 'c1'))
    notes.assert_called_once()
    assert not database.rows[CONV_PATH]['structured']['overview']
