"""What one look at the deletion marker answers when the marker cannot be read."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from database.conversation_effect_fence import (
    ConversationEffectSource,
    ConversationEffectSourceChanged,
    UndeletedConversation,
)
from database.conversation_markers import ConversationMarkersUnavailable
from tests.unit.test_process_conversation_free_tier_branch import _existing_desktop, pc  # noqa: F401  (module fixture)
from utils.conversations import export_marker
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.observability.fallback import ALLOWED_REASONS

CID = 'synthetic-conversation'
DOWN = ConversationMarkersUnavailable('down')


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


@pytest.mark.parametrize('error', [ConversationEffectSourceChanged('deleted'), DOWN])
def test_the_notes_boundary_keeps_the_answer_of_the_marker(monkeypatch, pc, error):  # noqa: F811
    """As a generic processing failure, a delete would be retried and a merge would end without its summary."""
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
    monkeypatch.setattr(pc, 'conversation_processing_http_exception', lambda _error: HTTPException(500))
    checkpoint = MagicMock(side_effect=error)
    with pytest.raises(type(error)):
        pc.get_structured(
            'uid',
            'en',
            _existing_desktop(CID),
            trigger=ProcessingTrigger.USER_REPROCESS,
            user_kept=True,
            revision_checkpoint=checkpoint,
        )
    checkpoint.assert_called_once_with('pre_notes')


class TestMemoryModelGuard:
    """The last look before a memory model call. The write transaction reads the same documents again."""

    @pytest.fixture
    def guard(self, monkeypatch, pc):  # noqa: F811
        monkeypatch.setattr(pc, 'require_active_account', lambda *a: None)

        def build(source, tombstone):
            client = MagicMock()
            marker = client.collection.return_value.document.return_value.collection.return_value.document.return_value
            marker.get.side_effect = tombstone
            return pc._memory_model_dispatch_guard('uid', client, source)

        return build

    def test_a_deleted_conversation_never_reaches_the_model(self, guard):
        check = guard(UndeletedConversation(CID), [SimpleNamespace(exists=True)])
        with pytest.raises(ConversationEffectSourceChanged):
            check()

    def test_an_unreadable_marker_stops_the_call_for_retry(self, guard):
        with pytest.raises(TimeoutError):
            guard(UndeletedConversation(CID), TimeoutError('down'))()

    def test_a_revision_bound_run_is_retried_by_its_caller(self, guard):
        with pytest.raises(TimeoutError):
            guard(ConversationEffectSource(CID, 1, 1), TimeoutError('down'))()
