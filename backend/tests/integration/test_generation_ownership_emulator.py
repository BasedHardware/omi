"""Check the temporary ownership of speech during a manual merge and subsequent generation."""

import asyncio
from threading import Event, get_ident
from unittest.mock import AsyncMock, Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.cloud.firestore_v1.client import Client
from google.cloud.firestore_v1.query import Query

from database import conversation_merge_jobs, conversations
from database.conversation_effect_fence import ConversationEffectSourceChanged
from database.conversation_markers import ConversationMarkersUnavailable
from models.conversation import Conversation
from models.structured import ActionItem, Structured
from tests.integration.test_generation_checkpoints_emulator import fact
from tests.integration.test_generation_rechecks_emulator import source, sync
from tests.integration.test_merge_own_audio_firestore import world
from tests.integration.test_smart_merge_deleted_marker_emulator import NEWER, pair
from utils.conversations import generation_disclosure as disclosure, lazy_enrichment, merge_conversations_job
from utils.conversations import merge_conversations, process_conversation as processing
from utils.llms import memory
from utils.conversations.factory import deserialize_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.recovery import RecoveryStructureUnavailableError

pytestmark = pytest.mark.integration


def prepare(world, kind):
    if kind == 'both':
        world.v3('first', 'left', 0, 10, 1)
    else:
        world.ordinary('first', (0, 10, 1))
    if kind in ('plain', 'revised'):
        world.ordinary('second', (100, 10, 2))
    else:
        world.v3('second', 'right', 100, 10, 2)
    world.seed()
    world.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    if kind in ('revised', 'sync'):
        world.documents.document('first').update({'sync_content_revision': 3, 'sync_live_target': True})


@pytest.fixture
def outputs(monkeypatch):
    sent = []
    tasks = []
    delayed = []
    controls = dict(later=False, before=lambda cid: None, submit=processing.submit_with_context)

    def notes(uid, language, conversation, *args, revision_checkpoint, **kwargs):
        revision_checkpoint('relevance')
        controls['before'](conversation.id)
        revision_checkpoint('notes')
        sent.append([line.text for line in conversation.transcript_segments])
        action = ActionItem(description='Send the report')
        return Structured(title='Combined', overview='Two sources', action_items=[action]), False

    def submit(executor, fn, *args, **kwargs):
        if controls['later']:
            delayed.append(lambda: fn(*args, **kwargs))
        else:
            fn(*args, **kwargs)

    def reconcile(uid, cid, items, **kwargs):
        tasks.extend(items)

    monkeypatch.setattr(processing, '_get_structured', notes)
    monkeypatch.setattr(processing, 'submit_with_context', submit)
    monkeypatch.setattr(processing.action_item_refresh_db, 'reconcile', reconcile)
    monkeypatch.setattr(processing, 'conversation_created_webhook', AsyncMock())
    for name in (
        '_enrich_meeting_context',
        'resolve_speakers_for_processing',
        'auto_folder_enabled',
        'trigger_conversation_apps',
        '_extract_memories',
        'update_goal_progress',
        'save_structured_vector',
        'announce_conversation_ready',
    ):
        monkeypatch.setattr(processing, name, Mock(return_value=None))
    monkeypatch.setattr(processing.ai_profile_refresh, 'schedule_refresh', Mock())
    monkeypatch.setattr(processing.funded_processing, 'enabled', lambda *_: False)
    return sent, tasks, delayed, controls


def run(world):
    job = conversation_merge_jobs.admit(world.uid, ['first', 'second'], True)
    assert job
    outcome = asyncio.run(merge_conversations_job.run(job['job_id'], job['dispatch_generation']))
    return job['merge_target_id'], outcome


@pytest.mark.parametrize('kind', ['plain', 'mixed', 'both', 'revised', 'sync'])
@pytest.mark.parametrize('later', [False, True])
def test_notes_and_held_tasks_straddle_claim_transfer(world, outputs, kind, later):
    prepare(world, kind)
    sent, tasks, delayed, controls = outputs
    controls['later'] = later
    target, outcome = run(world)
    assert outcome == 'completed'
    for callback in delayed:
        callback()
    row = conversations.get_conversation(world.uid, target)
    assert sent == [['Synthetic line first.', 'Synthetic line second.']]
    assert row['structured']['title'] == 'Combined'
    assert [item['description'] for item in tasks] == ['Send the report']
    assert disclosure.context(world.uid, [row]) == [row]
    assert disclosure.sourced(world.uid, [fact(target)]) == [fact(target)]
    if kind == 'plain':
        processing.process_conversation(world.uid, 'en', Conversation(**row), trigger=ProcessingTrigger.USER_REPROCESS)
        assert sent == [sent[0], sent[0]]


ERASURES = ['is_deleted', 'v3_owner_deleted', 'v3_text_erased', 'v3_recording_text_erased']


@pytest.mark.parametrize('key', ['first', 'second', 'right', 'target'])
@pytest.mark.parametrize(
    'change',
    [
        *ERASURES,
        'deleted',
        'v3_audio_erased',
        'v3_audio_purge_pending',
        'deleted_spans',
        'send_blocked_spans',
        'marker',
        'gone',
    ],
)
def test_pending_claim_does_not_authorize_withdrawn_speech(world, outputs, key, change):
    prepare(world, 'mixed')
    sent, tasks, _, controls = outputs

    def withdraw(target):
        cid = target if key == 'target' else key
        ref = world.documents.document(cid)
        if change == 'gone':
            ref.delete()
        elif change == 'marker':
            world.documents.parent.collection('deleted_conversations').document(cid).set({'erases_voice_samples': True})
        elif change.endswith('spans'):
            row = ref.get().to_dict()
            ref.update({change: [dict(start=row['started_at'], end=row['finished_at'], conversation_id='second')]})
        else:
            ref.update({change: True})

    controls['before'] = withdraw
    _, outcome = run(world)
    assert outcome != 'completed'
    assert not sent and not tasks


@pytest.mark.parametrize('kind', ['plain', 'sync', 'linked'])
@pytest.mark.parametrize('state', ['locked', 'outage', 'cut', 'discarded'])
def test_settlement_keeps_owed_effects(pair, monkeypatch, kind, state):
    if kind == 'linked':
        key = source(pair, NEWER)
        if state == 'discarded':
            pair.row(key).update({'discarded': True})
    if kind == 'sync':
        sync(pair, NEWER)
    row = pair.read(NEWER)
    patch = dict(status='completed', structured=dict(title='Done', overview='Saved'), is_locked=state == 'locked')
    if state == 'cut':
        patch['deleted_spans'] = [dict(start=row['started_at'], end=row['finished_at'], conversation_id='old')]
    pair.row(NEWER).update(patch)
    effects = Mock()
    monkeypatch.setattr(processing, 'apply_settled_enrichment', effects)
    if state == 'outage':
        saved = pair.read(NEWER)
        with monkeypatch.context() as outage:
            outage.setattr(conversations, 'get_conversation', lambda *a, **k: saved)
            if kind != 'plain':
                # Let the initial marker check succeed so this exercises the extra disclosure reads.
                outage.setattr(lazy_enrichment, 'deleted_ids', lambda *a, **k: set())
            outage.setattr(Query, 'stream', Mock(side_effect=ServiceUnavailable('unavailable')))
            outage.setattr(Client, 'get_all', Mock(side_effect=ServiceUnavailable('unavailable')))
            with pytest.raises((ConversationMarkersUnavailable, ServiceUnavailable)):
                lazy_enrichment.enrich_settled(pair.uid, NEWER, 'en')
    else:
        lazy_enrichment.enrich_settled(pair.uid, NEWER, 'en')
    assert effects.call_count == int(state in ('locked', 'discarded'))


@pytest.mark.parametrize('trigger', [ProcessingTrigger.SERVER_RECOVERY, ProcessingTrigger.SILENT_BACKFILL])
def test_failed_decode_stops_at_recovery_decision(pair, monkeypatch, trigger):
    row = dict(pair.read(NEWER), _recovery_transcript_decoded=False, transcript_segments=[])
    enrich = Mock(side_effect=AssertionError('unexpected enrichment'))
    monkeypatch.setattr(processing, '_enrich_meeting_context', enrich)
    monkeypatch.setattr(processing, 'resolve_speakers_for_processing', enrich)
    with pytest.raises(RecoveryStructureUnavailableError):
        processing.process_conversation(
            pair.uid, 'en', Conversation(**row), trigger=trigger, recovery_transcript_decoded=False
        )
    enrich.assert_not_called()


@pytest.mark.parametrize('count', [5, 15])
@pytest.mark.parametrize('change', ['marker', 'discarded', 'v3_audio_purge_pending'])
def test_backing_recording_withdrawals_across_prompt_sizes(pair, count, change):
    ids = [f'example-{n}' for n in range(count)]
    for cid in ids:
        pair.add(cid, 0, status='completed', structured={})
        source(pair, cid)
    key = 'source-' + ids[0]
    if change == 'marker':
        pair.mark_deleted(key)
    else:
        pair.row(key).update({change: True})
    facts = [fact(cid) for cid in ids]
    expected = facts if change == 'discarded' else facts[1:]
    assert disclosure.sourced(pair.uid, facts, released=True) == expected


@pytest.mark.parametrize('kind', ['plain', 'mixed', 'both'])
def test_held_task_runs_on_worker_during_cleanup(world, outputs, monkeypatch, kind):
    prepare(world, kind)
    _, tasks, _, controls = outputs
    submitter = None
    finished, worker_started = Event(), Event()
    futures = []
    read_inputs = merge_conversations._checked_inputs
    reconcile = processing.action_item_refresh_db.reconcile

    def checked(*args, **kwargs):
        if submitter is not None and get_ident() != submitter:
            # Reproduce a source read overtaken by deletion, without relying on scheduler timing.
            worker_started.set()
            assert finished.wait(15)
        return read_inputs(*args, **kwargs)

    def write(*args, **kwargs):
        assert submitter is not None and get_ident() != submitter
        worker_started.set()
        return reconcile(*args, **kwargs)

    def submit(executor, fn, *args, **kwargs):
        nonlocal submitter
        if fn is processing._save_action_items:
            submitter = get_ident()
        future = controls['submit'](executor, fn, *args, **kwargs)
        futures.append(future)
        if fn is processing._save_action_items:
            worker_started.wait(15)
        return future

    monkeypatch.setattr(merge_conversations, '_checked_inputs', checked)
    monkeypatch.setattr(processing.action_item_refresh_db, 'reconcile', write)
    monkeypatch.setattr(processing, 'submit_with_context', submit)
    try:
        target, outcome = run(world)
    finally:
        finished.set()
        for future in futures:
            future.result(timeout=15)
    assert outcome == 'completed' and worker_started.is_set()
    assert [(item['conversation_id'], item['description']) for item in tasks] == [(target, 'Send the report')]


@pytest.mark.parametrize('change', [*ERASURES, 'marker', 'deleted', 'is_locked'])
def test_sealed_target_still_checks_withdrawals(world, outputs, monkeypatch, change):
    prepare(world, 'mixed')
    sent, tasks, _, _ = outputs
    withdrawn = []

    def submit(executor, fn, *args, **kwargs):
        if fn is processing._save_action_items:
            target = args[1].id
            if change == 'marker':
                world.documents.parent.collection('deleted_conversations').document(target).set(
                    {'erases_voice_samples': True}
                )
            else:
                world.documents.document(target).update({change: True})
            withdrawn.append(target)
        fn(*args, **kwargs)

    monkeypatch.setattr(processing, 'submit_with_context', submit)
    target, _ = run(world)
    assert withdrawn == [target] and sent and not tasks


@pytest.mark.parametrize('count', [3, 9, 10, 40])
def test_recording_erasure_blocks_every_generation_reader(pair, monkeypatch, count):
    ids = [f'card-{i}' for i in range(count)]
    for cid in ids:
        pair.add(cid, 0, status='completed', structured={})
        source(pair, cid)
    rows = [pair.read(cid) for cid in ids]
    ref = pair.row('source-' + ids[0])
    original = ref.get().to_dict()
    monkeypatch.setitem(memory._prompt_data_cache, pair.uid, ('Owner', [], [], [fact(cid) for cid in ids]))
    assert memory.get_prompt_memories(pair.uid)[1].count('Example') == count
    assert disclosure.whole(pair.uid, rows[0]) and disclosure.context(pair.uid, rows) == rows
    notes = Mock(side_effect=AssertionError('erased recording reached notes'))
    monkeypatch.setattr(processing.v3_policy, 'full_notes', notes)
    for flag in ERASURES:
        ref.set({**original, flag: True})
        rendered = memory.get_prompt_memories(pair.uid)[1]
        assert 'Example card-0' not in rendered and rendered.count('Example') == count - 1
        assert disclosure.context(pair.uid, rows) == rows[1:]
        assert not disclosure.whole(pair.uid, rows[0])
        with pytest.raises(ConversationEffectSourceChanged):
            processing.get_structured(pair.uid, 'en', Conversation(**rows[0]), conversation_id=ids[0])
    notes.assert_not_called()


@pytest.mark.parametrize('flag', ['is_deleted', 'v3_text_erased'])
def test_redirected_recording_erasure_stops_generation(pair, flag):
    donor = source(pair, NEWER)
    original = pair.row(donor).get().to_dict()
    target = pair.row('successor')
    target.set(dict(original, id=target.id, sync_merged_from=[donor]))
    pair.row(donor).update({'deleted': True, 'sync_merged_into': target.id})
    item = deserialize_conversation(pair.read(NEWER))
    assert disclosure.current(pair.uid, item)
    target.update({flag: True})
    with pytest.raises(ConversationMarkersUnavailable):
        disclosure.current(pair.uid, item)
