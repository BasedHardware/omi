"""A conversation deleted before or while it is processed gets no summary and no effect.

A delete writes its marker first and can fail before it flags the row, so every step
reads the marker again instead of trusting the row it was handed.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from database.conversation_effect_fence import ConversationEffectSourceChanged
from database.conversation_markers import ConversationMarkersUnavailable
from models.structured import Structured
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


class Harness:
    """One conversation, a deletion marker that can appear during any stage, and what still ran after it."""

    def __init__(self, monkeypatch, pc):
        self.pc, self.deleted, self.delete_during, self.ran = pc, set(), None, []
        self.kept = []
        spies = _spy_managed_effects(monkeypatch, pc)
        _stub_completed_for_normal_path(monkeypatch, pc, CID)
        monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
        monkeypatch.setattr(pc, 'deleted_ids', self.read_marker)
        monkeypatch.setattr(pc, 'complete_explicit', MagicMock())
        monkeypatch.setattr(pc.conversations_db, 'update_conversation', MagicMock(return_value=True))
        spies['get_structured'].side_effect = self.stage('summary', (Structured(title='Synthetic title'), False))
        spies['trigger_apps'].side_effect = self.stage('apps')
        monkeypatch.setattr(pc.lifecycle_service, 'persist_processed_conversation', self.persist)
        monkeypatch.setattr(pc, '_extract_memories', self.stage('memories'))
        monkeypatch.setattr(pc, '_write_action_items', self.stage('tasks'))
        monkeypatch.setattr(pc, 'update_goal_progress', self.stage('goals'))
        monkeypatch.setattr(pc, 'conversation_created_webhook', AsyncMock())
        monkeypatch.setattr(pc, 'save_structured_vector', MagicMock())
        monkeypatch.setattr(pc, 'exclude_from_derived', lambda *a, **k: False)
        monkeypatch.setattr(pc, '_proposes_task_candidates', lambda *a, **k: False)
        monkeypatch.setattr(pc, 'submit_with_context', lambda _executor, run, *a, **k: run(*a, **k))

    def read_marker(self, uid, ids):
        return self.deleted & set(ids)

    def stage(self, name, result=None):
        def run(*_args, **kwargs):
            self.ran.append(name)
            if self.delete_during == name:
                self.deleted.add(CID)
            source = kwargs.get('effect_source')
            if source is not None:
                assert source == self.pc.UndeletedConversation(CID)
            return result

        return run

    def persist(self, *_args, **_kwargs):
        self.ran.append('persist')
        return CID not in self.deleted  # the real write reads the marker in its transaction

    def process(self, trigger=ProcessingTrigger.USER_REPROCESS):
        conversation = _existing_desktop(CID)
        return self.pc.process_conversation(
            'uid', 'en', conversation, trigger=trigger, persistence_observer=self.kept.append
        )


@pytest.fixture
def harness(monkeypatch, pc):  # noqa: F811
    return Harness(monkeypatch, pc)


def test_an_ordinary_conversation_gets_its_summary_and_every_effect(harness):
    harness.process()
    assert harness.ran == ['summary', *EFFECTS]
    assert harness.kept == [True]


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
        ('apps', ['summary', 'persist', 'apps', 'memories', 'goals']),
        ('memories', ['summary', 'persist', 'apps', 'memories', 'goals']),
    ],
)
def test_nothing_is_kept_or_sent_after_a_delete_during(harness, monkeypatch, during, expected):
    """Memories and goals still start: their own transaction reads the marker, which `stage` checks they get."""
    harness.delete_during = during
    if during == 'persist':
        persist = harness.persist

        def persisted_then_deleted(*args, **kwargs):
            kept = persist(*args, **kwargs)
            harness.deleted.add(CID)
            return kept

        monkeypatch.setattr(harness.pc.lifecycle_service, 'persist_processed_conversation', persisted_then_deleted)
    harness.process()
    assert harness.ran == expected


def test_the_model_call_inside_the_summary_is_checked_again(harness, monkeypatch):
    def structured(*_args, revision_checkpoint, **_kwargs):
        harness.deleted.add(CID)
        revision_checkpoint('pre_notes')
        raise AssertionError('the notes model must not be called')

    monkeypatch.setattr(harness.pc, '_get_structured', structured)
    harness.process()
    assert harness.ran == [] and harness.kept == [False]


def test_an_unreadable_marker_stops_the_summary_for_a_retry(harness, monkeypatch):
    monkeypatch.setattr(harness.pc, 'deleted_ids', MagicMock(side_effect=ConversationMarkersUnavailable('down')))
    with pytest.raises(ConversationMarkersUnavailable):
        harness.process()
    assert harness.ran == [] and harness.kept == []


def test_a_merge_survivor_is_judged_by_its_own_marker(harness):
    """A merge leaves a marker on each absorbed conversation and none on the new one."""
    harness.deleted.update({'absorbed-one', 'absorbed-two'})
    harness.process(ProcessingTrigger.MERGE)
    assert harness.ran[:2] == ['summary', 'persist'] and 'tasks' in harness.ran
    assert harness.kept == [True]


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
            monkeypatch.setattr(pc, 'deleted_ids', before)
            monkeypatch.setattr(pc, 'may_export', lambda uid, cid: at_export)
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
        delivery(before=MagicMock(side_effect=ConversationMarkersUnavailable('down')), at_export=True)
        assert not self.reminded


class TestMayExport:
    @pytest.fixture
    def check(self, monkeypatch):
        self.slept, self.counted = [], []
        monkeypatch.setattr(export_marker.time, 'sleep', self.slept.append)
        monkeypatch.setattr(export_marker, 'record_fallback', lambda **k: self.counted.append(k))

        def run(*reads):
            monkeypatch.setattr(export_marker, 'deleted_ids', MagicMock(side_effect=reads))
            return export_marker.may_export('uid', CID)

        return run

    def test_the_marker_decides(self, check):
        assert check(set()) is True and check({CID}) is False
        assert not self.slept and not self.counted

    def test_it_waits_for_a_readable_marker(self, check):
        assert check(DOWN, DOWN, set()) is True
        assert self.slept == [1, 5] and not self.counted

    def test_an_export_given_up_is_counted_without_ids(self, check):
        assert check(DOWN, DOWN, DOWN, DOWN) is False
        assert self.slept == [1, 5, 15]
        ((counted),) = self.counted
        assert counted['to_mode'] == 'task_kept_in_omi' and counted['reason'] in ALLOWED_REASONS
        assert CID not in str(counted) and 'uid' not in counted
