from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from utils.conversations import action_item_extraction as extraction


@pytest.fixture(autouse=True)
def profile(monkeypatch):
    monkeypatch.setattr(extraction, 'get_user_full_name', lambda *_: 'Riley Vale')


def test_another_owners_offer_and_request_are_not_the_owners_tasks():
    offered = {
        'description': 'Review the resume',
        'owner_name': 'Morgan',
        'capture_kind': 'clear_commitment',
        'context': 'Morgan offered a resume review to Riley',
    }
    unrelated = {
        'description': 'Ask Riley to review the resume',
        'owner_name': 'Morgan',
        'capture_kind': 'clear_commitment',
        'context': 'Morgan needs a review from Riley',
    }
    assert extraction.filter_extracted_items('synthetic-owner', [offered, unrelated]) == []
    assert offered['owner_name'] == 'Morgan'


def test_provenance_cannot_be_overridden_by_projection():
    item = SimpleNamespace(
        description='Send the file',
        completed=False,
        created_at=None,
        updated_at=None,
        due_at=None,
        completed_at=None,
        owner_name='Riley',
    )
    conversation = SimpleNamespace(
        id='conversation-1', is_locked=False, structured=SimpleNamespace(action_items=[item])
    )
    rows = extraction.action_items_for_write(
        'synthetic-owner', conversation, datetime.now(timezone.utc), lambda *_: {'conversation_id': None}
    )
    assert rows[0]['conversation_id'] == 'conversation-1'


def test_media_suppression_skips_extracted_items(monkeypatch):
    from utils.conversations import media_consumers

    monkeypatch.setattr(media_consumers, '_policy', lambda: lambda *_a, **_k: True)
    conversation = SimpleNamespace(
        id='conversation-1', content_kind='media', structured=SimpleNamespace(action_items=[])
    )
    monkeypatch.setenv('MEDIA_NOISE_MODE', 'serve')
    assert (
        extraction.action_items_for_write('synthetic-owner', conversation, datetime.now(timezone.utc), lambda *_: {})
        == []
    )
