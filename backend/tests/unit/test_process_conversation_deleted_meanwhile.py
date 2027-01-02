"""A conversation deleted before or while it is processed gets no summary and no effect.

A delete writes its marker first and can fail before it flags the row, so every step
reads the marker again instead of trusting the row it was handed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from database.action_item_refresh import Rewrite
from database.conversation_effect_fence import ConversationEffectSourceChanged, UndeletedConversation
from database.conversation_markers import ConversationMarkersUnavailable
from models.conversation_enums import ConversationSource
from models.structured import ActionItem, Structured
from tests.unit.test_process_conversation_free_tier_branch import (  # noqa: F401  (module fixture)
    _existing_desktop,
    _spy_managed_effects,
    _stub_completed_for_normal_path,
    pc,
)
from utils.conversations import export_marker
from utils.conversations.processing_trigger import ProcessingTrigger

CID = 'synthetic-conversation'
DOWN = ConversationMarkersUnavailable('down')
EFFECTS = ('persist', 'apps', 'memories', 'tasks', 'goals')
FIRST_EFFECTS = ('persist', 'folder', 'apps', 'memories', 'tasks', 'goals', 'audio', 'webhook')


class Harness:
    """One conversation, a deletion marker that can appear during any stage, and what still ran after it."""

    def __init__(self, monkeypatch, pc):
        self.pc, self.deleted, self.delete_during, self.ran = pc, set(), None, []
        self.kept, self.slept, self.counted = [], [], []
        self.delete_after = self.unreadable_after = None
        self.unreadable_reads = float('inf')  # counted from the stage in `unreadable_after`; '' is the start
        spies = _spy_managed_effects(monkeypatch, pc)
        _stub_completed_for_normal_path(monkeypatch, pc, CID)
        monkeypatch.setattr(pc, '_get_conversation_obj', lambda *a, **k: self.conversation)
        now = datetime.now(timezone.utc)
        self.conversation = _existing_desktop(CID).model_copy(
            update={
                'started_at': now - timedelta(minutes=5),
                'finished_at': now,
                'private_cloud_sync_enabled': True,
                'source': ConversationSource.omi,  # its tasks are written, not proposed
                'structured': Structured(
                    title='Synthetic title', action_items=[ActionItem(description='Send the synthetic report')]
                ),
            }
        )
        monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
        monkeypatch.setattr(pc, 'deleted_ids', self.read_marker)
        monkeypatch.setattr(
            pc.search_disclosure.conversations, 'get_conversations_by_id_without_photos', self.reload_for_index
        )
        monkeypatch.setattr(export_marker, 'deleted_ids', self.read_marker)
        monkeypatch.setattr(export_marker.time, 'sleep', self.slept.append)
        for module in (pc, export_marker):
            monkeypatch.setattr(module, 'record_fallback', lambda **k: self.counted.append(k))
        spies['get_structured'].side_effect = self.stage('summary', (self.conversation.structured, False))
        self.summary = spies['get_structured']
        spies['extract_memories_inner'].side_effect = self.memories
        spies['trigger_apps'].side_effect = self.stage('apps')
        spies['assign_folder'].side_effect = self.stage('folder', ('folder', 0.9, ''))
        monkeypatch.setattr(pc, 'auto_folder_enabled', lambda: True)
        monkeypatch.setattr(pc.lifecycle_service, 'persist_processed_conversation', self.persist)
        monkeypatch.setattr(pc, 'update_goal_progress', self.goals)
        monkeypatch.setattr(pc, 'conversation_created_webhook', AsyncMock(side_effect=self.stage('webhook')))
        monkeypatch.setattr(pc.conversations_db, 'rebuild_playback_list', self.stage('audio', []))
        monkeypatch.setattr(pc.conversation_capture, 'canonical_conversation_fields', lambda *a: {})
        monkeypatch.setattr(pc.action_item_refresh_db, 'replace', self.create_tasks)
        monkeypatch.setattr(pc, '_deliver_written_action_items', MagicMock())
        monkeypatch.setattr(pc, 'submit_with_context', lambda _executor, run, *a, **k: run(*a, **k))

    def reload_for_index(self, uid, ids, *, include_discarded, verify_transcript):
        assert ids == [CID] and include_discarded and verify_transcript
        return [] if CID in self.deleted else [self.conversation.model_dump()]

    def read_marker(self, uid, ids):
        if self.unreadable_after in ('', *self.ran) and self.unreadable_reads > 0:
            self.unreadable_reads -= 1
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
        if self.delete_after == 'memories':
            self.deleted.add(CID)

    def goals(self, _uid, _conversation, *, effect_source):
        assert effect_source == UndeletedConversation(CID)
        self.stage('goals')()

    def create_tasks(self, _uid, conversation_id, items):
        assert conversation_id == CID
        if CID in self.deleted:  # as the task transaction does with that id
            return Rewrite()
        self.stage('tasks')()
        return Rewrite(live=[{**item, 'id': 'task'} for item in items], created=['task' for _ in items])

    def process(self, trigger=ProcessingTrigger.USER_REPROCESS, **kwargs):
        return self.pc.process_conversation(
            'uid', 'en', _existing_desktop(CID), trigger=trigger, persistence_observer=self.kept.append, **kwargs
        )


@pytest.fixture
def harness(monkeypatch, pc):  # noqa: F811
    monkeypatch.setattr(pc.search_disclosure.conversations, 'get_conversation_raw_snapshot', lambda *a, **kw: {})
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


def test_a_reprocess_of_a_conversation_deleted_after_its_memories_stores_no_task(harness):
    harness.delete_after = 'memories'
    harness.process()
    assert harness.ran == ['summary', 'persist', 'apps', 'memories', 'goals']


@pytest.mark.parametrize('deferred', [False, True], ids=['inline', 'finalizer'])
@pytest.mark.parametrize('unreadable_after', ['persist', 'folder'])
def test_a_transient_marker_failure_costs_a_live_conversation_no_effect(harness, unreadable_after, deferred):
    """The finalizer never rebuilds these effects, so whatever is skipped here is lost for good."""
    harness.unreadable_after = unreadable_after
    harness.unreadable_reads = 2
    if deferred:
        effects = []
        harness.process(
            ProcessingTrigger.CLIENT_FINALIZE, defer_derived_effects=True, derived_effects_observer=effects.append
        )
        effects[0]()
    else:
        harness.process(ProcessingTrigger.CLIENT_FINALIZE)
    assert harness.ran == ['summary', *FIRST_EFFECTS]
    assert harness.slept == [1, 5] and not harness.counted


def test_no_new_prompt_when_the_marker_stays_unreadable(harness):
    harness.unreadable_after = 'persist'
    with pytest.raises(ConversationMarkersUnavailable):
        harness.process(ProcessingTrigger.CLIENT_FINALIZE)
    assert harness.ran == ['summary', 'persist']


def test_effects_wait_for_a_marker_that_becomes_readable(harness):
    harness.delete_during = harness.unreadable_after = 'persist'
    harness.unreadable_reads = 1
    harness.process(ProcessingTrigger.CLIENT_FINALIZE)
    assert harness.ran == ['summary', 'persist'] and len(harness.slept) == 1 and not harness.counted


def test_the_model_call_inside_the_summary_is_checked_again(harness):
    def structured(*_args, revision_checkpoint, **_kwargs):
        harness.deleted.add(CID)
        revision_checkpoint('pre_notes')
        raise AssertionError('the notes model must not be called')

    harness.summary.side_effect = structured
    harness.process()
    assert harness.ran == [] and harness.kept == [False]


def test_an_unreadable_marker_stops_the_summary_for_a_retry(harness):
    harness.unreadable_after = ''
    with pytest.raises(ConversationMarkersUnavailable):
        harness.process()
    assert harness.ran == [] and harness.kept == []


def test_a_merge_survivor_is_judged_by_its_own_marker(harness):
    """A merge marks only conversations its sources had absorbed earlier: never a source, never the new one."""
    harness.deleted.update({'absorbed-earlier-one', 'absorbed-earlier-two'})
    harness.process(ProcessingTrigger.MERGE)
    assert harness.ran[:2] == ['summary', 'persist'] and 'tasks' in harness.ran
    assert harness.kept == [True]


def test_an_unreadable_marker_does_not_lose_the_tasks(harness):
    """Nothing runs this again for a live conversation, and the write itself reads the marker."""
    harness.unreadable_after = ''
    harness.pc._save_action_items('uid', harness.conversation, (), ProcessingTrigger.CAPTURE_END)
    assert harness.ran == ['tasks']
