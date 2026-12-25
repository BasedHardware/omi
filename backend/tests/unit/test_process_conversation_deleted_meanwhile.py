"""A conversation deleted before or while it is processed gets no summary and no effect.

A delete writes its marker first and can fail before it flags the row, so every step
reads the marker again instead of trusting the row it was handed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from database.conversation_effect_fence import (
    ConversationEffectSource,
    ConversationEffectSourceChanged,
    UndeletedConversation,
)
from database.conversation_markers import ConversationMarkersUnavailable
from models.structured import ActionItem, Structured
from tests.unit.test_process_conversation_free_tier_branch import (  # noqa: F401  (module fixture)
    _existing_desktop,
    _spy_managed_effects,
    _stub_completed_for_normal_path,
    pc,
)
from utils.conversations import export_marker
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.observability.fallback import ALLOWED_REASONS

CID = 'synthetic-conversation'
DOWN = ConversationMarkersUnavailable('down')
EFFECTS = ('persist', 'apps', 'memories', 'tasks', 'goals')
FIRST_EFFECTS = ('persist', 'folder', 'apps', 'memories', 'tasks', 'goals', 'audio', 'webhook')


class Harness:
    """One conversation, a deletion marker that can appear during any stage, and what still ran after it."""

    def __init__(self, monkeypatch, pc):
        self.pc, self.deleted, self.delete_during, self.ran = pc, set(), None, []
        self.kept, self.slept, self.counted = [], [], []
        self.unreadable_after = None
        spies = _spy_managed_effects(monkeypatch, pc)
        _stub_completed_for_normal_path(monkeypatch, pc, CID)
        monkeypatch.setattr(pc, '_get_conversation_obj', lambda *a, **k: self.conversation)
        now = datetime.now(timezone.utc)
        self.conversation = _existing_desktop(CID).model_copy(
            update={
                'started_at': now - timedelta(minutes=5),
                'finished_at': now,
                'private_cloud_sync_enabled': True,
                'structured': Structured(
                    title='Synthetic title', action_items=[ActionItem(description='Send the synthetic report')]
                ),
            }
        )
        monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
        monkeypatch.setattr(pc, 'deleted_ids', self.read_marker)
        monkeypatch.setattr(export_marker, 'deleted_ids', self.read_marker)
        monkeypatch.setattr(export_marker.time, 'sleep', self.slept.append)
        for module in (pc, export_marker):
            monkeypatch.setattr(module, 'record_fallback', lambda **k: self.counted.append(k))
        monkeypatch.setattr(pc, 'complete_explicit', MagicMock())
        monkeypatch.setattr(pc.conversations_db, 'update_conversation', MagicMock(return_value=True))
        spies['get_structured'].side_effect = self.stage('summary', (self.conversation.structured, False))
        spies['trigger_apps'].side_effect = self.stage('apps')
        spies['assign_folder'].side_effect = self.stage('folder', ('folder', 0.9, ''))
        monkeypatch.setattr(pc, 'auto_folder_enabled', lambda: True)
        monkeypatch.setattr(pc.lifecycle_service, 'persist_processed_conversation', self.persist)
        monkeypatch.setattr(pc, '_extract_memories', self.memories)
        monkeypatch.setattr(pc, 'update_goal_progress', self.goals)
        monkeypatch.setattr(pc, 'conversation_created_webhook', AsyncMock(side_effect=self.stage('webhook')))
        monkeypatch.setattr(pc.conversations_db, 'create_audio_files_from_chunks', self.stage('audio', []))
        monkeypatch.setattr(pc, 'save_structured_vector', MagicMock())
        monkeypatch.setattr(pc, 'exclude_from_derived', lambda *a, **k: False)
        monkeypatch.setattr(pc, '_proposes_task_candidates', lambda *a, **k: False)
        monkeypatch.setattr(pc.conversation_capture, 'canonical_conversation_fields', lambda *a: {})
        monkeypatch.setattr(pc.action_items_db, 'get_action_items_by_conversation', lambda *a: [])
        monkeypatch.setattr(pc.action_items_db, 'create_action_items_batch', self.create_tasks)
        monkeypatch.setattr(pc, '_deliver_written_action_items', MagicMock())
        monkeypatch.setattr(pc, 'submit_with_context', lambda _executor, run, *a, **k: run(*a, **k))

    def read_marker(self, uid, ids):
        if self.unreadable_after in self.ran:
            raise DOWN
        return self.deleted & set(ids)

    def stage(self, name, result=None):
        def run(*_args, **_kwargs):
            self.ran.append(name)
            if self.delete_during == name:
                self.deleted.add(CID)
            return result

        return run

    def persist(self, *_args, **_kwargs):
        """The real write reads the marker in its transaction, so a delete `during` it lands just after."""
        kept = CID not in self.deleted
        self.stage('persist')()
        return kept

    def memories(self, _uid, _conversation, *, effect_source):
        assert effect_source == UndeletedConversation(CID)
        self.stage('memories')()
        if CID in self.deleted:  # as the memory transaction does with that authority
            raise ConversationEffectSourceChanged('deleted')

    def goals(self, _uid, _conversation, *, effect_source):
        assert effect_source == UndeletedConversation(CID)
        self.stage('goals')()

    def create_tasks(self, _uid, items, *, source_conversation_id, **_kwargs):
        assert source_conversation_id == CID
        if CID in self.deleted:  # as the task transaction does with that id
            raise ConversationEffectSourceChanged('deleted')
        self.stage('tasks')()
        return ['task' for _ in items]

    def process(self, trigger=ProcessingTrigger.USER_REPROCESS, **kwargs):
        return self.pc.process_conversation(
            'uid', 'en', _existing_desktop(CID), trigger=trigger, persistence_observer=self.kept.append, **kwargs
        )


@pytest.fixture
def harness(monkeypatch, pc):  # noqa: F811
    return Harness(monkeypatch, pc)


@pytest.mark.parametrize(
    ('trigger', 'effects'),
    [(ProcessingTrigger.USER_REPROCESS, EFFECTS), (ProcessingTrigger.CLIENT_FINALIZE, FIRST_EFFECTS)],
)
def test_an_ordinary_conversation_gets_its_summary_and_every_effect(harness, trigger, effects):
    harness.process(trigger)
    assert harness.ran == ['summary', *effects]
    assert harness.kept == [True] and not harness.counted


def test_a_conversation_deleted_before_the_summary_never_reaches_the_model(harness):
    harness.deleted.add(CID)
    harness.process()
    assert harness.ran == []
    assert harness.kept == [False]


@pytest.mark.parametrize(
    ('during', 'expected'),
    [
        ('summary', ['summary', 'persist']),
        ('persist', ['summary', 'persist']),
        ('folder', ['summary', 'persist', 'folder']),
        ('apps', ['summary', 'persist', 'folder', 'apps', 'memories']),
        ('memories', ['summary', 'persist', 'folder', 'apps', 'memories']),
    ],
)
def test_nothing_is_kept_or_sent_after_a_delete_during(harness, during, expected):
    """Memories still start after `apps`: their own transaction reads the marker and refuses."""
    harness.delete_during = during
    harness.process(ProcessingTrigger.CLIENT_FINALIZE)
    assert harness.ran == expected


def test_a_reprocess_of_a_conversation_deleted_after_its_memories_stores_no_task(harness, monkeypatch):
    memories = harness.memories

    def stored_then_deleted(*args, **kwargs):
        memories(*args, **kwargs)
        harness.deleted.add(CID)

    monkeypatch.setattr(harness.pc, '_extract_memories', stored_then_deleted)
    harness.process()
    assert harness.ran == ['summary', 'persist', 'apps', 'memories', 'goals']


@pytest.mark.parametrize('deferred', [False, True], ids=['inline', 'finalizer'])
@pytest.mark.parametrize('unreadable_after', ['persist', 'folder'])
def test_an_unreadable_marker_costs_a_live_conversation_no_effect(harness, unreadable_after, deferred):
    """The finalizer never rebuilds these effects, so whatever is skipped here is lost for good."""
    harness.unreadable_after = unreadable_after
    if deferred:
        effects = []
        harness.process(
            ProcessingTrigger.CLIENT_FINALIZE, defer_derived_effects=True, derived_effects_observer=effects.append
        )
        effects[0]()
    else:
        harness.process(ProcessingTrigger.CLIENT_FINALIZE)
    assert harness.ran == ['summary', *FIRST_EFFECTS]
    assert {c['to_mode'] for c in harness.counted} == {'write_time_check'}
    assert all(c['reason'] in ALLOWED_REASONS and CID not in str(c) and 'uid' not in c for c in harness.counted)


def test_effects_wait_for_a_marker_that_becomes_readable(harness, monkeypatch):
    harness.delete_during = 'persist'
    read, failures = harness.read_marker, [DOWN]

    def once_unreadable(uid, ids):
        if 'persist' in harness.ran and failures:
            raise failures.pop()
        return read(uid, ids)

    monkeypatch.setattr(export_marker, 'deleted_ids', once_unreadable)
    harness.process(ProcessingTrigger.CLIENT_FINALIZE)
    assert harness.ran == ['summary', 'persist'] and len(harness.slept) == 1 and not harness.counted


def test_the_model_call_inside_the_summary_is_checked_again(harness, monkeypatch):
    def structured(*_args, revision_checkpoint, **_kwargs):
        harness.deleted.add(CID)
        revision_checkpoint('pre_notes')
        raise AssertionError('the notes model must not be called')

    monkeypatch.setattr(harness.pc, '_get_structured', structured)
    harness.process()
    assert harness.ran == [] and harness.kept == [False]


@pytest.mark.parametrize('error', [ConversationEffectSourceChanged('deleted'), DOWN])
def test_the_notes_boundary_keeps_the_answer_of_the_marker(harness, monkeypatch, error):
    """As a generic processing failure, a delete would be retried and a merge would end without its summary."""
    monkeypatch.setattr(harness.pc, 'conversation_processing_http_exception', lambda _error: HTTPException(500))
    checkpoint = MagicMock(side_effect=error)
    with pytest.raises(type(error)):
        harness.pc.get_structured(
            'uid',
            'en',
            _existing_desktop(CID),
            trigger=ProcessingTrigger.USER_REPROCESS,
            user_kept=True,
            revision_checkpoint=checkpoint,
        )
    checkpoint.assert_called_once_with('pre_notes')


def test_an_unreadable_marker_stops_the_summary_for_a_retry(harness, monkeypatch):
    monkeypatch.setattr(harness.pc, 'deleted_ids', MagicMock(side_effect=DOWN))
    with pytest.raises(ConversationMarkersUnavailable):
        harness.process()
    assert harness.ran == [] and harness.kept == []


def test_a_merge_survivor_is_judged_by_its_own_marker(harness):
    """A merge marks only conversations its sources had absorbed earlier: never a source, never the new one."""
    harness.deleted.update({'absorbed-earlier-one', 'absorbed-earlier-two'})
    harness.process(ProcessingTrigger.MERGE)
    assert harness.ran[:2] == ['summary', 'persist'] and 'tasks' in harness.ran
    assert harness.kept == [True]


class TestTaskProposals:
    """On desktop tasks are only proposed, after a model call that can take long."""

    @pytest.fixture
    def propose(self, harness, monkeypatch):
        pc, capture = harness.pc, harness.pc.conversation_capture  # noqa: F811
        self.events = []
        monkeypatch.setattr(pc, '_proposes_task_candidates', lambda *a: True)
        monkeypatch.setattr(pc, 'emit_product_event', lambda **k: self.events.append(k['event']))
        monkeypatch.setattr(pc.finalization_tasks, 'commit_capture', harness.stage('settled'))
        monkeypatch.setattr(capture, 'prepare_wake_word_capture_gate', harness.stage('model'))

        def create(*_args):
            if CID in harness.deleted:  # as each candidate's own transaction does
                raise ConversationEffectSourceChanged('deleted')
            harness.stage('proposed')()

        monkeypatch.setattr(capture, 'process_conversation_before_legacy', create)
        return lambda **kwargs: pc._save_action_items('uid', harness.conversation, (), **kwargs)

    def test_a_live_conversation_proposes(self, harness, propose):
        propose()
        assert harness.ran == ['model', 'proposed'] and self.events == ['Task Extracted']

    def test_deleted_before_the_model_call(self, harness, propose):
        harness.deleted.add(CID)
        propose()
        assert harness.ran == [] and not self.events

    @pytest.mark.parametrize('job', [None, 'job'])
    def test_deleted_during_the_model_call(self, harness, propose, job):
        """A delete is an answer, not a failure: nothing is counted and the finalizer retries nothing."""
        harness.delete_during = 'model'
        propose(finalization_job_id=job)
        assert harness.ran == ['model'] + (['settled'] if job else [])
        assert not self.events and not harness.counted

    def test_an_unreadable_marker_does_not_lose_the_proposals(self, harness, monkeypatch, propose):
        monkeypatch.setattr(export_marker, 'deleted_ids', MagicMock(side_effect=DOWN))
        propose()
        assert harness.ran == ['model', 'proposed'] and self.events == ['Task Extracted']


def test_an_unreadable_marker_does_not_lose_the_tasks(harness, monkeypatch):
    """Nothing runs this again for a live conversation, and the write itself reads the marker."""
    monkeypatch.setattr(export_marker, 'deleted_ids', MagicMock(side_effect=DOWN))
    harness.pc._save_action_items('uid', harness.conversation, (), ProcessingTrigger.CAPTURE_END)
    assert harness.ran == ['tasks']


class TestMemoryModelGuard:
    """The last look before a memory model call. The write transaction reads the same documents again."""

    @staticmethod
    def check(pc, monkeypatch, source, *, tombstone):  # noqa: F811
        monkeypatch.setattr(pc, 'require_active_account', lambda *a: None)
        client = MagicMock()
        marker = client.collection.return_value.document.return_value.collection.return_value.document.return_value
        marker.get.side_effect = tombstone
        return pc._memory_model_dispatch_guard('uid', client, source)

    def test_a_deleted_conversation_never_reaches_the_model(self, pc, monkeypatch):  # noqa: F811
        check = self.check(pc, monkeypatch, UndeletedConversation(CID), tombstone=[SimpleNamespace(exists=True)])
        with pytest.raises(ConversationEffectSourceChanged):
            check()

    def test_an_unreadable_marker_does_not_lose_the_memories(self, pc, monkeypatch):  # noqa: F811
        self.check(pc, monkeypatch, UndeletedConversation(CID), tombstone=TimeoutError('down'))()

    def test_a_revision_bound_run_is_retried_by_its_caller(self, pc, monkeypatch):  # noqa: F811
        source = ConversationEffectSource(CID, 1, 1)
        with pytest.raises(TimeoutError):
            self.check(pc, monkeypatch, source, tombstone=TimeoutError('down'))()


class TestTaskDelivery:
    """Tasks are stored; a delete lands before the phone reminder or the export to another app."""

    @pytest.fixture
    def delivery(self, monkeypatch, pc):  # noqa: F811
        self.exported, self.reminded, queued = [], [], []
        row = {'id': 'task', 'description': 'Synthetic task', 'due_at': _existing_desktop(CID).finished_at}
        monkeypatch.setattr(pc, 'emit_product_event', MagicMock())
        monkeypatch.setattr(pc.action_items_db, 'get_action_items_by_ids', lambda uid, ids: [row])
        monkeypatch.setattr(pc, 'send_action_item_data_message', lambda **k: self.reminded.append(k))
        monkeypatch.setattr(pc, 'upsert_action_item_vectors_batch', MagicMock())
        monkeypatch.setattr(pc, 'skip_old_export', lambda *a: False)
        monkeypatch.setattr(pc, 'submit_with_context', lambda _executor, run: queued.append(run))

        async def export(_uid, items):
            self.exported.extend(items)

        monkeypatch.setattr(pc, 'auto_sync_action_items_batch', export)
        identity = SimpleNamespace(
            items=[{'description': 'Synthetic task'}],
            deliver_after_persist=False,
            deliverable=lambda items: items,
            reconcile_kept_reminder=lambda *a: False,
        )

        def deliver(*, before, at_export):
            monkeypatch.setattr(export_marker, 'deleted_ids', before)
            monkeypatch.setattr(export_marker.time, 'sleep', lambda _seconds: None)
            monkeypatch.setattr(pc, 'may_send_tasks', lambda uid, cid: at_export)
            pc._deliver_written_action_items('uid', _existing_desktop(CID), identity, ['task'])
            for run in queued:
                run()

        return deliver

    def test_a_live_conversation_reminds_and_exports(self, delivery):
        delivery(before=lambda uid, ids: set(), at_export=True)
        assert len(self.reminded) == 1 and len(self.exported) == 1

    def test_deleted_before_delivery(self, delivery):
        delivery(before=lambda uid, ids: set(ids), at_export=True)
        assert not self.reminded and not self.exported

    def test_deleted_while_the_export_waits_its_turn(self, delivery):
        delivery(before=lambda uid, ids: set(), at_export=False)
        assert not self.exported

    def test_an_unreadable_marker_sends_no_reminder(self, delivery):
        delivery(before=MagicMock(side_effect=DOWN), at_export=True)
        assert not self.reminded and len(self.exported) == 1  # the export has its own look

    def test_a_reminder_waits_for_a_readable_marker(self, delivery):
        delivery(before=MagicMock(side_effect=[DOWN, set()]), at_export=True)
        assert len(self.reminded) == 1


class TestMaySendTasks:
    @pytest.fixture
    def check(self, monkeypatch):
        self.slept, self.counted = [], []
        monkeypatch.setattr(export_marker.time, 'sleep', self.slept.append)
        monkeypatch.setattr(export_marker, 'record_fallback', lambda **k: self.counted.append(k))

        def run(*reads):
            monkeypatch.setattr(export_marker, 'deleted_ids', MagicMock(side_effect=reads))
            return export_marker.may_send_tasks('uid', CID)

        return run

    def test_the_marker_decides(self, check):
        assert check(set()) is True and check({CID}) is False
        assert not self.slept and not self.counted

    def test_it_waits_for_a_readable_marker(self, check):
        assert check(DOWN, DOWN, set()) is True
        assert self.slept == [1, 5] and not self.counted

    def test_a_delivery_given_up_is_counted_without_ids(self, check):
        assert check(DOWN, DOWN, DOWN) is False
        assert self.slept == [1, 5]
        ((counted),) = self.counted
        assert counted['to_mode'] == 'task_kept_in_omi' and counted['reason'] in ALLOWED_REASONS
        assert CID not in str(counted) and 'uid' not in counted
