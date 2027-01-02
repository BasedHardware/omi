"""Tasks of a conversation deleted meanwhile: none is proposed, no reminder is sent and nothing is exported."""

from __future__ import annotations

import pytest

from database.action_item_refresh import Rewrite
from database.conversation_effect_fence import ConversationEffectSourceChanged
from database.conversation_markers import ConversationMarkersUnavailable
from models.structured import ActionItem, Structured
from tests.unit.test_process_conversation_free_tier_branch import _existing_desktop, pc  # noqa: F401  (module fixture)
from utils.conversations import export_marker

CID = 'synthetic-conversation'


class Marker:
    """The deletion marker as the next looks see it: absent, deleted, or unreadable for some looks."""

    def __init__(self):
        self.deleted, self.unreadable = False, 0

    def read(self, _uid, ids):
        if self.unreadable:
            self.unreadable -= 1
            raise ConversationMarkersUnavailable('down')
        return set(ids) if self.deleted else set()


@pytest.fixture
def marker(monkeypatch):
    marker = Marker()
    monkeypatch.setattr(export_marker, 'deleted_ids', marker.read)
    monkeypatch.setattr(export_marker.time, 'sleep', lambda _seconds: None)
    return marker


@pytest.fixture
def events(monkeypatch, pc):  # noqa: F811
    events = []
    monkeypatch.setattr(pc, 'emit_product_event', lambda **k: events.append(k['event']))
    return events


class TestProposals:
    """On desktop tasks are only proposed, after a model call that can take long."""

    @pytest.fixture
    def propose(self, monkeypatch, pc, marker, events):  # noqa: F811
        monkeypatch.setattr(pc.search_disclosure.conversations, 'get_conversation_raw_snapshot', lambda *a, **kw: {})
        self.ran, self.delete_during_model, capture = [], False, pc.conversation_capture
        conversation = _existing_desktop(CID).model_copy(
            update={'structured': Structured(title='Synthetic', action_items=[ActionItem(description='Send it')])}
        )

        def model(*_args, **_kwargs):
            self.ran.append('model')
            marker.deleted = marker.deleted or self.delete_during_model

        def create(*_args):
            if marker.deleted:  # as each candidate's own transaction does
                raise ConversationEffectSourceChanged('deleted')
            self.ran.append('proposed')

        monkeypatch.setattr(pc.finalization_tasks, 'commit_capture', lambda *a, **k: self.ran.append('settled'))
        monkeypatch.setattr(capture, 'prepare_wake_word_capture_gate', model)
        monkeypatch.setattr(capture, 'process_conversation_before_legacy', create)
        return lambda **kwargs: pc._save_action_items('uid', conversation, (), **kwargs)

    def test_a_live_conversation_proposes(self, propose, events):
        propose()
        assert self.ran == ['model', 'proposed'] and events == ['Task Extracted']

    def test_deleted_before_the_model_call(self, propose, marker, events):
        marker.deleted = True
        propose()
        assert self.ran == [] and not events

    @pytest.mark.parametrize('job', [None, 'job'])
    def test_deleted_during_the_model_call(self, propose, events, job):
        """A delete is an answer, not a failure: the finalizer's capture is settled and nothing is retried."""
        self.delete_during_model = True
        propose(finalization_job_id=job)
        assert self.ran == ['model'] + (['settled'] if job else []) and not events

    def test_proposals_wait_for_a_readable_marker(self, propose, marker, events):
        marker.unreadable = 100
        with pytest.raises(ConversationMarkersUnavailable):
            propose(finalization_job_id='job')
        assert not self.ran and not events
        marker.unreadable = 1
        propose()
        assert self.ran == ['model', 'proposed'] and events == ['Task Extracted']


class TestDelivery:
    """Tasks are stored; a delete lands before the phone reminder or the export to another app."""

    @pytest.fixture
    def delivery(self, monkeypatch, pc, marker, events):  # noqa: F811
        self.exported, self.reminded, queued = [], [], []
        row = {'id': 'task', 'description': 'Synthetic task', 'due_at': _existing_desktop(CID).finished_at}

        async def export(_uid, items):
            self.exported.extend(items)

        monkeypatch.setattr(pc.action_items_db, 'get_action_items_by_ids', lambda uid, ids: [row])
        monkeypatch.setattr(pc, 'send_action_item_data_message', lambda **k: self.reminded.append(k))
        monkeypatch.setattr(pc, 'skip_old_export', lambda *a: False)
        monkeypatch.setattr(pc, 'submit_with_context', lambda _executor, run: queued.append(run))
        monkeypatch.setattr(pc, 'auto_sync_action_items_batch', export)
        written = Rewrite(live=[{'id': 'task', 'description': 'Synthetic task'}], created=['task'])

        def deliver(while_queued=lambda: None):
            pc._deliver_written_action_items('uid', _existing_desktop(CID), written, after_vectors=False)
            while_queued()
            for run in queued:
                run()

        return deliver

    def test_a_live_conversation_reminds_and_exports(self, delivery):
        delivery()
        assert len(self.reminded) == 1 and len(self.exported) == 1

    def test_deleted_before_delivery(self, delivery, marker):
        marker.deleted = True
        delivery()
        assert not self.reminded and not self.exported

    def test_deleted_while_the_export_waits_its_turn(self, delivery, marker):
        delivery(while_queued=lambda: setattr(marker, 'deleted', True))
        assert len(self.reminded) == 1 and not self.exported

    def test_an_unreadable_marker_sends_nothing(self, delivery, marker):
        marker.unreadable = 100
        delivery()
        assert not self.reminded and not self.exported

    def test_the_reminder_and_the_export_each_wait_for_a_readable_marker(self, delivery, marker):
        marker.unreadable = 1
        delivery(while_queued=lambda: setattr(marker, 'unreadable', 1))
        assert len(self.reminded) == 1 and len(self.exported) == 1
