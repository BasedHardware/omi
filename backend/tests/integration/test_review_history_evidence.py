"""Conversation evidence for applied memory edits and pending proposals."""

import pytest

from database import review_store
from tests.integration.test_correction_history_emulator import _delete, cards, history, plane, route  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('owner', ['gone', 'kept'])
def test_source_evidence(cards, route, history, owner, caplog):
    user = review_store.user(cards.uid)
    memory = user.collection('review_changes').document('memory')
    proposal = user.collection('review_proposals').document('proposal')
    change = {
        'change': {'refs': [], 'context': {'segments': [{'text': 'Synthetic'}]}},
        'memory_edit': {'memory_id': 'm'},
        'phase': 'applied',
        'before': {'memory_id': 'm', 'evidence': [{'conversation_id': owner}]},
    }
    memory.set(review_store.encode_doc(cards.uid, change))
    records = {f'conversations/{owner}': {'id': owner}}
    queued = {'item': {'kind': 'agent_proposal'}, 'source': {'records': records}, 'status': 'pending'}
    proposal.set(review_store.encode_doc(cards.uid, queued))
    assert _delete(route).status_code == 204
    assert [ref.get().exists for ref in (memory, proposal)] == [owner == 'kept'] * 2
    assert 'undecided=' not in caplog.text


def test_mixed_and_partial_evidence(cards, route, history, caplog):
    user = review_store.user(cards.uid)
    refs = []
    for i, extra in enumerate(({'conversation_id': 'kept'}, {}, {'source_type': 'other', 'source_id': 'record'})):
        change = {
            'change': {'refs': [], 'context': {'segments': [{'text': 'Synthetic'}]}},
            'memory_edit': {'memory_id': 'm'},
            'phase': 'applied',
            'before': {'memory_id': 'm', 'evidence': [{'conversation_id': 'gone'}, extra]},
        }
        ref = user.collection('review_changes').document(f'example-{i}')
        ref.set(review_store.encode_doc(cards.uid, change))
        refs.append(ref)
    for i, records in enumerate(
        (
            {'conversations/gone': {'id': 'kept'}},
            {'conversations/gone': {'id': 'gone'}, 'conversations/kept': {'id': 'kept'}},
            {'conversations/gone': None},
        )
    ):
        ref = user.collection('review_proposals').document(f'example-{i}')
        queued = {'item': {'kind': 'agent_proposal'}, 'source': {'records': records}, 'status': 'pending'}
        ref.set(review_store.encode_doc(cards.uid, queued))
        refs.append(ref)
    assert _delete(route).status_code == 204
    assert all(ref.get().exists for ref in refs)
    assert 'undecided=6' in caplog.text
