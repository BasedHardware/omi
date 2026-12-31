"""Conversation evidence for pending proposals."""

import pytest

from database import review_store
from tests.integration.test_correction_history_emulator import delete_card, cards, history, plane, route  # noqa: F401

__all__ = ['cards', 'plane', 'route', 'history']

pytestmark = pytest.mark.integration


def _proposal(uid, name, records):
    ref = review_store.user(uid).collection('review_proposals').document(name)
    row = {'item': {'kind': 'agent_proposal'}, 'source': {'records': records}, 'status': 'pending'}
    ref.set(review_store.encode_doc(uid, row))
    return ref


@pytest.mark.parametrize('owner', ['gone', 'kept'])
def test_source_evidence(cards, route, history, owner, caplog):
    proposal = _proposal(cards.uid, 'proposal', {f'conversations/{owner}': {'id': owner}})
    assert delete_card(route).status_code == 204
    assert proposal.get().exists == (owner == 'kept')
    assert 'undecided=' not in caplog.text


def test_several_owners(cards, route, history, caplog):
    examples = [
        {'conversations/gone': {'id': 'kept'}},
        {'conversations/gone': {'id': 'gone'}, 'conversations/kept': {'id': 'kept'}},
        {'conversations/gone': None},
    ]
    refs = [_proposal(cards.uid, f'example-{i}', records) for i, records in enumerate(examples)]
    assert delete_card(route).status_code == 204
    assert all(ref.get().exists for ref in refs)
    assert 'undecided=3' in caplog.text
