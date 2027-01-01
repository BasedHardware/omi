"""Exercise the final outline claim, prior titles and relevance dispatch with local stored speech."""

from datetime import timedelta
from time import monotonic
from unittest.mock import Mock

import pytest

from database import conversations_v3_context
from database.conversation_effect_fence import ConversationEffectSourceChanged
from models.pre_pairing_quarantine import QUARANTINE_REASON
from tests.integration.test_conversations_v3_fewer_requests_firestore import DAY, pair, recording
from tests.integration.test_recording_intervals_emulator import local_reconcile
from tests.unit.test_conversations_v3_stream import real_notes_seam
from utils.conversations import process_conversation as processor, relevance_jev
from utils.conversations.factory import deserialize_conversation
from utils.conversations.relevance import RelevanceDecision
from utils.conversations.v3 import context, service
from utils.other.list_budget import ListReadBudget

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures('local_reconcile')
@pytest.mark.asyncio
@pytest.mark.parametrize(
    'race', ['marker', 'waiting', 'locked', 'erased', 'legacy', 'text', 'quarantine', 'reason', 'clean']
)
async def test_outline_rechecks_after_planning(pair, monkeypatch, race):
    arm = pair.old
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'key')
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'on')
    doc = arm.coll.document('phone')
    doc.set(recording('phone', DAY, 3))
    original = service.store.outline_attempt

    def claim(*args, **kwargs):
        if race == 'marker':
            arm.user.collection('deleted_conversations').document(doc.id).set({'id': doc.id})
        elif race != 'clean':
            doc.update(
                {
                    'waiting': {'send_blocked_spans': [{}]},
                    'locked': {'is_locked': True},
                    'erased': {'v3_audio_erased': True},
                    'legacy': {'is_deleted': True},
                    'text': {'v3_text_erased': True},
                    'quarantine': {'pre_pairing_quarantined': True},
                    'reason': {'home_hidden_reason': QUARANTINE_REASON},
                }[race]
            )
        return original(*args, **kwargs)

    model = Mock(return_value='')
    monkeypatch.setattr(service.store, 'outline_attempt', claim)
    monkeypatch.setattr(service.models, 'outline', model)
    await service.reconcile(arm.user.id, background=False)
    assert model.called == (race == 'clean')
    if model.called:
        assert 'Synthetic line' in str(model.call_args)


def test_earlier_outline_context_excludes_deleted_titles(pair):
    arm = pair.old
    for key, fields in [
        ('public', {}),
        ('removed', {}),
        ('locked', {'is_locked': True}),
        ('legacy', {'is_deleted': True}),
        ('erased', {'v3_text_erased': True}),
        ('deferred', {'processing_deferred': True}),
        ('waiting', {'send_blocked_spans': [{}]}),
        ('lost', {'v3_recording_ids': ['missing']}),
    ]:
        row = recording(key, DAY, 3, recording=False, structured={'title': key}, **fields)
        arm.coll.document(key).set(row)
    arm.user.collection('deleted_conversations').document('removed').set({'id': 'removed'})
    end = DAY + timedelta(minutes=15)
    titles = conversations_v3_context.earlier_titles(
        arm.user.id, DAY, end, ListReadBudget(deadline_monotonic=monotonic() + 5)
    )
    rendered = context.outline_block({'lines': [{'start': end, 'segment': {}}]}, ({'_timezone': 'UTC'}, [], titles))
    assert 'public' in rendered and all(
        key not in rendered for key in ('locked', 'waiting', 'removed', 'lost', 'legacy', 'erased', 'deferred')
    )


@pytest.mark.parametrize(
    'case', ['deleted_spans', 'send_blocked_spans', 'is_locked', 'v3_audio_erased', 'missing', 'clean']
)
def test_relevance_and_notes_inputs(pair, real_notes_seam, monkeypatch, case):
    arm = pair.old
    fields = (
        {}
        if case == 'clean'
        else (
            {'v3_recording_ids': ['missing']}
            if case == 'missing'
            else {case: [dict(start=DAY, end=DAY + timedelta(minutes=1))] if case.endswith('_spans') else True}
        )
    )
    doc = arm.coll.document('topic')
    doc.set(recording('topic', DAY, 3, recording=False, structured={}, **fields))
    conversation = deserialize_conversation(doc.get().to_dict())
    monkeypatch.setattr(processor, 'content_minimum', lambda *a, **kw: None)
    monkeypatch.setattr(processor, 'quiet_minimum', lambda *a, **kw: None)
    monkeypatch.setattr(processor, 'relevance_arm', lambda *a: 'jev')
    monkeypatch.setattr(processor, 'jev_tier_applies', lambda *a: True)
    model = Mock(return_value=None)
    monkeypatch.setattr(relevance_jev, 'ask_jev', model)

    def decide(**args):
        args['jev_discard_probability']()
        return RelevanceDecision('keep', 'model', 'synthetic', args['trigger'])

    monkeypatch.setattr(processor, 'decide_relevance', decide)
    if case in ('clean', 'is_locked'):
        notes, discarded = processor._get_structured(arm.user.id, 'en', conversation)
        assert not discarded and notes.title == 'An intentional plan'
        assert 'Synthetic line' in model.call_args.args[0]
        assert real_notes_seam
    else:
        from database.conversation_markers import ConversationMarkersUnavailable

        with pytest.raises(ConversationMarkersUnavailable if case == 'missing' else ConversationEffectSourceChanged):
            processor._get_structured(arm.user.id, 'en', conversation)
        assert not model.called and not real_notes_seam
