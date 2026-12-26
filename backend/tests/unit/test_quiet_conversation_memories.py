"""A quiet conversation without a recording gets memories by the same rules as an ordinary one, and nothing else.

The harness runs the real processing with a deletion marker that can appear during any stage.
"""

from unittest.mock import MagicMock

import pytest

from database.conversation_effect_fence import (
    ConversationEffectSource,
    ConversationEffectSourceChanged,
    UndeletedConversation,
)
from tests.unit.test_process_conversation_deleted_meanwhile import CID, Harness
from tests.unit.test_process_conversation_free_tier_branch import pc  # noqa: F401
from utils.conversations.processing_trigger import ProcessingTrigger as Trigger
from utils.enrichment.admission import SyncConversationPersistenceFenced

OWN_CHECK = [Trigger.SMART_MERGE, Trigger.CLIENT_FINALIZE]  # No revision to hold on to, only "not deleted".
ALL = [*OWN_CHECK, Trigger.SYNC_UPDATE, Trigger.BACKLOG_CHOICE]


@pytest.fixture
def quiet(monkeypatch, pc):  # noqa: F811
    harness = Harness(monkeypatch, pc)
    harness.conversation.v3_quiet_repair = True
    harness.sources = []

    def memories(_uid, _conversation, *, effect_source):
        harness.sources.append(effect_source)
        harness.stage('memories')()
        if CID in harness.deleted:  # As the memory transaction does with that source.
            raise ConversationEffectSourceChanged('deleted')

    monkeypatch.setattr(pc, '_extract_memories', memories)
    monkeypatch.setattr(pc, 'save_structured_vector', MagicMock())
    return harness


def run(harness, trigger, deferred):
    """``deferred``: a finishing job runs the memories itself, after its claim."""
    if not deferred:
        return harness.process(trigger)
    effects = []
    harness.process(trigger, defer_derived_effects=True, derived_effects_observer=effects.append)
    assert 'memories' not in harness.ran
    for effect in effects:
        effect()


@pytest.mark.parametrize('deferred', [False, True])
@pytest.mark.parametrize('trigger', ALL)
def test_only_memories_are_made_and_they_carry_a_check(quiet, trigger, deferred):
    run(quiet, trigger, deferred)
    assert quiet.ran == ['summary', 'persist', 'memories']
    quiet.pc.save_structured_vector.assert_called_once()
    [source] = quiet.sources
    if trigger in OWN_CHECK:
        assert source == UndeletedConversation(CID)
    else:
        assert type(source) is ConversationEffectSource and source.conversation_id == CID


@pytest.mark.parametrize('deferred', [False, True])
@pytest.mark.parametrize('trigger', ALL)
def test_a_conversation_deleted_while_its_notes_were_saved_gets_none(quiet, trigger, deferred):
    quiet.delete_during = 'persist'
    run(quiet, trigger, deferred)
    assert quiet.ran == ['summary', 'persist'] and quiet.sources == []
    quiet.pc.save_structured_vector.assert_not_called()  # Nor a search entry.


@pytest.mark.parametrize('trigger', ALL)
def test_a_delete_during_the_memories_ends_as_for_an_ordinary_one(quiet, trigger):
    quiet.delete_during = 'memories'
    if trigger in OWN_CHECK:
        quiet.process(trigger)
    else:
        with pytest.raises(SyncConversationPersistenceFenced):  # The job reads this as "someone else changed it".
            quiet.process(trigger)
    assert quiet.ran == ['summary', 'persist', 'memories']


@pytest.mark.parametrize('deferred', [False, True])
@pytest.mark.parametrize('trigger', ALL)
def test_a_hidden_conversation_gets_none(quiet, trigger, deferred):
    quiet.conversation.discarded = True
    quiet.summary.side_effect = quiet.stage('summary', (quiet.conversation.structured, True))
    run(quiet, trigger, deferred)
    assert 'persist' in quiet.ran and quiet.sources == []


@pytest.mark.parametrize('deferred', [False, True])
def test_content_kept_out_of_everything_derived_gets_none(quiet, monkeypatch, deferred):
    monkeypatch.setattr(quiet.pc, 'exclude_from_derived', lambda *_a, **_k: True)
    run(quiet, Trigger.SYNC_UPDATE, deferred)
    assert quiet.ran == ['summary', 'persist'] and quiet.sources == []
