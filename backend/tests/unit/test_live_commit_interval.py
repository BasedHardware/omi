"""Drive the real listen loop and strict transaction fake without wall-clock sleeps."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from database import conversations as db
from models.message_event import TranslationEvent
from routers.listen import transcripts
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_timeline_round3 import T0, UID, _processor, _seed_row, _v2_segment


@pytest.mark.parametrize('speaker_only', [False, True])
async def test_one_commit_per_conversation_across_live_ticks_then_teardown(monkeypatch, speaker_only):
    monkeypatch.setenv('TRANSLATION_DEMAND_GATE_ENABLED', 'true')
    store = StrictFirestore()
    prior = [
        dict(id=key, text=key.title() + '.', start=i, end=i + 0.3, speaker='SPEAKER_00', is_user=False)
        for i, key in enumerate(('one', 'two'))
    ]
    row = _seed_row(store, 'c', started_at=datetime.fromtimestamp(T0, timezone.utc), segments=prior)
    row['audio_timeline'] = {'version': 2}
    processor, _ = _processor(monkeypatch, store, current='c')
    host = processor.host
    host.state.active = True
    host.state.capture_timeline_v2 = True
    host.speakers.tasks = []
    host.speakers.drain = AsyncMock()
    host.translation_language = 'fr'
    processor.translation_lock = asyncio.Lock()
    processor._ready_translations = {}
    processor._translation_retries = set()
    processor._flush_backoff_until = 0
    processor._flush_failures = 0
    _seed_row(store, 'other', started_at=datetime.fromtimestamp(T0, timezone.utc), segments=prior)
    original = host.persistence.call
    now = 0.0
    monkeypatch.setattr(transcripts, 'time', SimpleNamespace(monotonic=lambda: now, time=lambda: T0 + now))
    calls = []
    events = []
    host.send_event = lambda event: events.append(event) if isinstance(event, TranslationEvent) else None

    async def persist(fn, *args, **kwargs):
        if fn in (db.update_conversation_segments, db.materialize_translations):
            calls.append((round(now, 3), args[1], fn))
        if fn is db.materialize_translations:
            before = len(store.transactions)
            result = fn(*args, **kwargs)
            assert len(store.transactions) == before + 1
            assert len(store.transactions[-1].updates) == 1
            return result
        return await original(fn, *args, **kwargs)

    waits = []

    async def wait(seconds):
        nonlocal now
        waits.append(round(seconds, 3))
        now += seconds
        if len(waits) == 1:
            if speaker_only:
                host.speakers.segment_assignments = {'one': 'person'}
                host.state.speaker_map_dirty = True
            else:
                processor.enqueue([_v2_segment('new', T0 + 10, T0 + 10.2, 'c', text='New speech.')])
            for source, target in (('one', 'un'), ('two', 'deux')):
                assert await processor._on_translation_ready(source, target, 'en', 'c')
            assert await processor._on_translation_ready('one', 'un', 'en', 'other')
        elif len(waits) == 2:
            assert list(processor._ready_translations) == ['c']
            # Continuous speech must not starve the deferred translation batch.
            processor.enqueue([_v2_segment('later', T0 + 15, T0 + 15.2, 'c', text='Later speech.')])
        elif len(waits) == 3:
            assert not processor._ready_translations
            assert processor.segment_buffer[0]['id'] == 'later'
        elif len(waits) == 5:
            processor.enqueue([_v2_segment('idle', T0 + 19, T0 + 19.2, 'c', text='After silence.')])
        elif len(waits) == 6:
            host.state.active = False
            host.speakers.segment_assignments.clear()
            return True
        assert len(waits) < 6
        return False

    host.wait = wait
    host.persistence.call = persist
    await processor.process_loop()
    assert waits == [0.6, 1.1, 1.1, 1.1, 0.6, 1.1]
    assert calls == [
        (0.6, 'other', db.materialize_translations),
        (0.6, 'c', db.update_conversation_segments),
        (1.7, 'c', db.materialize_translations),
        (2.8, 'c', db.update_conversation_segments),
        (4.5, 'c', db.update_conversation_segments),
    ]
    assert [s['translations'][0]['text'] for s in events[0].segments] == ['un', 'deux']
    assert not processor._has_unsaved_work()

    host.state.active = True
    for key in ('one', 'two'):
        assert await processor._on_translation_ready(key, 'fin', 'en', 'c')
    assert processor._has_unsaved_work()
    host.state.active = False
    await processor.flush_translations()
    assert not processor._has_unsaved_work()
    assert len(calls) == 6 and calls[-1][2] is db.materialize_translations
    assert [s['translations'][0]['text'] for s in events[-1].segments] == ['fin', 'fin']


@pytest.mark.parametrize('fail', [False, True])
async def test_viewed_batch_releases_reservation_after_commit_or_bounded_failure(monkeypatch, fail):
    from config.translation import TranslationProvider
    from tests.unit.test_translation_coordinator_demand import flags, segment
    from tests.unit.translation_test_support import FakeProvider, build_service, translations
    from utils import translation_coordinator as coordinator
    from utils.translation_demand import TranslationDemand

    flags(monkeypatch)
    demand = TranslationDemand(lambda: 0)
    demand.observe({'foreground': True, 'transcript_visible': True, 'translation_demand_version': 1})
    service, _ = build_service(
        {
            TranslationProvider.luna: FakeProvider(
                TranslationProvider.luna, [translations(('Yến spoke with the elder about 2025.', 'vi'))]
            )
        }
    )
    host = SimpleNamespace(
        limits=SimpleNamespace(max_segment_buffer_size=100, max_photo_buffer_size=100),
        request=SimpleNamespace(uid=UID),
        state=SimpleNamespace(active=True, current_conversation_id='c'),
        translation_language='en',
        receiver=SimpleNamespace(translation_demand=demand),
        send_event=lambda event: None,
    )
    processor = transcripts.TranscriptProcessor(host)
    worker = processor.translation_coordinator
    worker.translation_service = service
    token = object()
    released = []
    monkeypatch.setattr(coordinator, 'reserve_translation', lambda *a, **kw: (token, 'admitted'))
    monkeypatch.setattr(coordinator, 'reservation_is_current', lambda value: value is token and not released)
    monkeypatch.setattr(coordinator, 'release_translation', lambda value, chars: released.append(value))
    monkeypatch.setattr(db, 'reservation_is_current', coordinator.reservation_is_current)
    store = StrictFirestore()
    _seed_row(store, 'c', started_at=datetime.fromtimestamp(T0, timezone.utc), segments=[segment().model_dump()])
    processor.cache.get = AsyncMock()
    queued = asyncio.Event()

    async def ready(*args):
        receipt = await processor._on_translation_ready(*args)
        queued.set()
        return receipt

    async def persist(fn, *args, **kwargs):
        if fail:
            raise ConnectionError('store unavailable')
        return fn(*args, firestore_client=store, **kwargs)

    host.persistence = SimpleNamespace(call=persist)
    worker.on_translation_ready = ready
    state = worker._get_or_create_state('s')
    worker._batch_buffer.append(('s', segment().text, 'c', state.version))
    task = worker._spawn(worker._flush_batch(), 'provider')
    await asyncio.wait_for(queued.wait(), 3)
    assert not released and not state.committed_text
    if fail:
        await processor._drain_ready_translations()
        assert not released and processor._has_unsaved_work()
        await processor._drain_ready_translations()
        await asyncio.wait_for(task, 3)
        assert not state.committed_text
    else:
        await asyncio.wait_for(processor.flush_translations(), 3)
        assert state.committed_text == segment().text
    assert task.done() and released == [token] and not processor._has_unsaved_work()


def test_stale_translation_cannot_block_another_segment(monkeypatch):
    monkeypatch.setenv('TRANSLATION_DEMAND_GATE_ENABLED', 'true')
    store = StrictFirestore()
    _seed_row(
        store,
        'c',
        started_at=datetime.fromtimestamp(T0, timezone.utc),
        segments=[dict(id='a', text='changed'), dict(id='b', text='yes')],
    )
    accepted = db.materialize_translations(
        UID,
        'c',
        [db.TranslationWrite('a', 'old', 'fr', 'ancien'), db.TranslationWrite('b', 'yes', 'fr', 'oui')],
        firestore_client=store,
    )
    assert list(accepted) == [1]
    assert accepted[1]['translations'] == [{'lang': 'fr', 'text': 'oui'}]
    assert len(store.transactions) == 1 and len(store.transactions[0].updates) == 1


def test_expired_reservation_does_not_discard_unrelated_legacy_result(monkeypatch):
    from database.translation_admission import TranslationReservation

    monkeypatch.setenv('TRANSLATION_DEMAND_GATE_ENABLED', 'true')
    monkeypatch.setattr(db, 'reservation_is_current', lambda reservation: False)
    token = TranslationReservation(('a', 'b', 'c', 'd'), 'expired', 10)
    store = StrictFirestore()
    _seed_row(
        store,
        'c',
        started_at=datetime.fromtimestamp(T0, timezone.utc),
        segments=[dict(id='a', text='old'), dict(id='b', text='yes')],
    )
    accepted = db.materialize_translations(
        UID,
        'c',
        [
            db.TranslationWrite('a', 'old', 'fr', 'ancien', policy_version='viewed_v1', reservation=token),
            db.TranslationWrite('b', 'yes', 'fr', 'oui'),
        ],
        firestore_client=store,
    )
    assert list(accepted) == [1]
    assert len(store.transactions) == 1 and len(store.transactions[0].updates) == 1
