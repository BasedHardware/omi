"""Late conversation updates against loopback Firestore."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

import fakeredis
import pytest
from fastapi import BackgroundTasks, HTTPException

from database import conversations as store, processing_attention as attention, redis_db
from models.structured import Structured
from routers import conversations as router, pending_work
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401
from utils.conversations import process_conversation as processor
from utils.sync import minimal_redrive

pytestmark = pytest.mark.integration


@pytest.fixture
def source(monkeypatch, plane):
    cache = fakeredis.FakeRedis()
    cache.set(f'user:{plane.uid}:data_protection_level', 'standard')
    monkeypatch.setattr(redis_db, 'r', cache)
    monkeypatch.setattr(redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', cache)
    monkeypatch.setattr(store, 'invalidate_people_stats_cache', Mock())
    monkeypatch.setattr(store, '_sync_conversation_search_index', Mock())
    monkeypatch.setattr(store, '_delete_conversation_search_index', Mock())
    ref = plane.client.document(f'users/{plane.uid}/conversations/source')
    now = datetime.now(timezone.utc)
    ref.set(
        dict(
            id=ref.id,
            status='completed',
            source='omi',
            created_at=now,
            started_at=now,
            finished_at=now,
            recording=False,
            has_photos=False,
            structured={'title': 'Outing'},
            transcript_segments=[dict(text='Let us go to the park.', start=0.0, end=1.0, id='line', is_user=True)],
            data_protection_level='standard',
        )
    )
    return ref


@pytest.mark.parametrize('writer', ['processing', 'upsert', 'patch'])
@pytest.mark.parametrize('marker', [False, None, 'omitted'])
def test_late_update(plane, source, writer, marker, caplog):
    caplog.set_level('INFO', logger='database.recording_writes')
    data = {'id': source.id, 'structured': {'title': 'Picnic'}, 'status': 'completed'}
    if marker != 'omitted':
        data['recording'] = marker
    elif writer == 'patch':
        data['structured.title'] = data.pop('structured')['title']
    source.update({'recording': True})
    before = source.get()
    for _ in range(2):
        if writer == 'processing':
            result = store.persist_processing_result_with_lifecycle(plane.uid, deepcopy(data))
        elif writer == 'upsert':
            result = store.upsert_conversation_with_lifecycle(plane.uid, deepcopy(data))
        else:
            data.pop('status', None)
            result = store.update_conversation(plane.uid, source.id, deepcopy(data))
        assert source.get().update_time == before.update_time
        assert result is False
    messages = [record.message for record in caplog.records if record.name == 'database.recording_writes']
    assert messages == [f'event=recording_write_refused reason={writer}'] * 2
    store._sync_conversation_search_index.assert_not_called()
    store._delete_conversation_search_index.assert_not_called()


@pytest.fixture
def effects(monkeypatch):
    monkeypatch.setattr(processor, '_enrich_meeting_context', lambda *args: None)
    monkeypatch.setattr(processor, 'resolve_speakers_for_processing', lambda *a, **kw: False)
    monkeypatch.setattr(processor, '_conversation_people', lambda *args: [])
    unexpected = Mock(side_effect=lambda *a, **kw: pytest.fail('Unexpected follow-up work'))
    for name in (
        'trigger_conversation_apps',
        '_extract_memories',
        '_save_action_items',
        'submit_with_context',
        'save_structured_vector',
        '_write_action_items',
    ):
        monkeypatch.setattr(processor, name, unexpected)
    monkeypatch.setattr(router, 'schedule_reprocessed_learning', unexpected)
    return unexpected


@pytest.mark.parametrize('when', ['claim', 'start', 'finish'])
def test_reprocess(plane, source, monkeypatch, when, effects):
    claim = attention.claim
    hidden = []

    def hide():
        source.update({'recording': True})
        hidden.append(source.get().update_time)

    def acquire(*args, **kwargs):
        if when == 'claim':
            hide()
        return claim(*args, **kwargs)

    def generate(*args, **kwargs):
        if when == 'finish':
            hide()
        return Structured(title='Picnic', overview='Meet at the park.'), False

    model = Mock(side_effect=generate)
    monkeypatch.setattr(attention, 'claim', acquire)
    monkeypatch.setattr(processor, '_get_structured', model)
    with pytest.raises(HTTPException) as refused:
        run = router._prepare_reprocess(source.id, None, None, None, plane.uid, None, BackgroundTasks(), None)
        if when == 'start':
            hide()
        run()
    assert refused.value.status_code == 404
    assert model.call_count == int(when == 'finish')
    assert hidden == [source.get().update_time]
    claims = list(source.collection('processing_retry_claims').stream())
    assert [claim.to_dict()['state'] for claim in claims] == ([] if when == 'claim' else ['failed'])
    effects.assert_not_called()
    store._sync_conversation_search_index.assert_not_called()
    store._delete_conversation_search_index.assert_not_called()


def test_retry_after_generation(plane, source, monkeypatch, effects):
    def generate(*args, **kwargs):
        source.update({'recording': True})
        return Structured(title='Picnic', overview='Meet at the park.'), False

    model = Mock(side_effect=generate)
    monkeypatch.setattr(processor, '_get_structured', model)
    operation, owned = attention.claim(plane.uid, source.id, idempotency_key='retry')
    assert owned
    pending_work.run_claimed_retry(plane.uid, None, operation, BackgroundTasks(), automatic=True)
    assert operation['state'] == 'failed'
    before = source.get()
    with pytest.raises(attention.ClaimRejected):
        attention.claim(plane.uid, source.id, idempotency_key='retry')
    assert before.to_dict()['structured'] == {'title': 'Outing'}
    assert source.get().update_time == before.update_time
    model.assert_called_once()
    effects.assert_not_called()


def test_title_job(plane, source, monkeypatch):
    def title(*args):
        source.update({'recording': True})
        return 'Picnic', 'Meet at the park.'

    generate = Mock(side_effect=title)
    monkeypatch.setattr(minimal_redrive, 'generate_title', generate)
    assert minimal_redrive._title_new_conversation(plane.uid, source.id) == 'fenced'
    assert source.get().to_dict()['structured'] == {'title': 'Outing'}
    generate.assert_called_once()


def test_patch_rechecks_after_concurrent_change(plane, source, monkeypatch):
    prepare = store._prepare_conversation_for_write

    def change(*args, **kwargs):
        source.update({'recording': True})
        return prepare(*args, **kwargs)

    monkeypatch.setattr(store, '_prepare_conversation_for_write', change)
    assert not store.update_conversation(plane.uid, source.id, {'structured.title': 'Picnic'})
    assert source.get().to_dict()['structured'] == {'title': 'Outing'}


@pytest.mark.parametrize('owner', ['current', 'other'])
def test_summary_lease(plane, source, owner):
    lease = {'summary_processing_owner': owner, 'summary_processing_lease_until': 100}
    source.update({'recording': True, **lease})
    before = source.get().to_dict()
    context = store.summary_delivery.PROCESS_CONTEXT
    token = context.set(dict(claimed=True, owner='current', lease_until=100))
    try:
        assert not store.persist_processing_result_with_lifecycle(
            plane.uid, dict(id=source.id, structured={'title': 'Picnic'}, status='completed', recording=False)
        )
    finally:
        context.reset(token)
    after = source.get().to_dict()
    if owner == 'current':
        before['summary_processing_lease_until'] = 0
        # The Home commit hook versions the lease update too.
        if 'home_source_version' in after:
            assert after['home_source_version'] != before.get('home_source_version')
            before['home_source_version'] = after['home_source_version']
    assert after == before
    store._sync_conversation_search_index.assert_not_called()
    store._delete_conversation_search_index.assert_not_called()
