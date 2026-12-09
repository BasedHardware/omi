"""Keep the Go ordinary-sync persist mask tied to the Python payload builder."""

from datetime import datetime, timezone
import json
from pathlib import Path

from models.conversation import Conversation
from utils.conversations.process_conversation import _normal_persist_payload


def test_go_sync_field_mask_covers_python_persist_payload():
    contract = Path(__file__).resolve().parents[3] / 'backend-go/internal/adapters/conversations/sync_field_mask.json'
    mask = json.loads(contract.read_text(encoding='utf-8'))
    conversation = Conversation(
        id='synthetic-sync-mask',
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        started_at=None,
        finished_at=None,
        structured={},
    )
    payload = _normal_persist_payload(conversation, clear_terminal_marker=True)
    groups = [set(keys) for name, keys in mask.items() if name != 'conditional_fields']
    covered = set().union(*groups)
    assert sum(map(len, groups)) == len(covered), 'A field belongs to one group'
    assert payload.keys() == covered, (payload.keys() - covered, covered - payload.keys())
    # JSON preserves the distinction between false, zero, null and an empty list.
    actual_defaults = {key: payload[key] for key in mask['defaults']}
    assert json.dumps(actual_defaults, sort_keys=True) == json.dumps(mask['defaults'], sort_keys=True)

    pending = conversation.model_copy(update={'processing_state': 'local_pending', 'summary_retryable': True})
    clearing = _normal_persist_payload(pending, clear_terminal_marker=True)
    assert clearing.keys() - covered == set(mask['conditional_fields'])
    assert all(clearing[key] is None for key in mask['conditional_fields'])
