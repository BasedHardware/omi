"""Stored proactive intents outlive their producer: old rows must stay addressable and parseable."""

from datetime import datetime, timezone

import database.chat_first_intents as intents_db
from models.chat_first import ProactiveIntent

NOW = datetime(2026, 7, 13, 12, tzinfo=timezone.utc)


def test_stored_row_identities_are_stable():
    assert (
        intents_db.proactive_intent_id('user-1', account_generation=1, source_key='source', continuity_key='key')
        == 'cfi_abb297975d74b559a17abbe1d68f746b'
    )
    assert (
        intents_db.proactive_deferral_id('user-1', account_generation=1, continuity_key='key')
        == 'cfd_0415ae386cbfbe540614e378a0d5235e'
    )


def test_stored_intent_model_tolerates_new_fields_and_unknown_terminal_state():
    parsed = ProactiveIntent.model_validate(
        {
            'intent_id': 'intent-rolling-deploy',
            'continuity_key': 'rolling-deploy',
            'account_generation': 7,
            'source': 'capture_arrival',
            'blocks': [{'type': 'captureLink', 'conversation_id': 'capture-1', 'summary': 'Capture'}],
            'delivery_state': 'future_terminal_state',
            'created_at': NOW,
            'last_deferral_at': NOW,
            'newer_revision_field': True,
        }
    )

    assert parsed.delivery_state == 'dead_letter'
