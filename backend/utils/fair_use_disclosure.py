"""What support may read of a stored fair-use event."""

import re
from typing import Any

# The classifier's own output that is not text about a conversation.
_CLASSIFIER_FIELDS = ('misuse_score', 'usage_type', 'confidence', 'model', 'prompt_version')
# The model writes the id too, so a phrase in its place is left out.
_CONVERSATION_ID = re.compile(r'[\w.:-]{1,128}')


def disclosed_event(event: dict[str, Any]) -> dict[str, Any]:
    """Leave out what the classifier wrote about the owner's conversations.

    A title, a ``reason`` or the ``reasoning`` can describe a conversation, or a part of one, that
    the owner deleted since. An evidence entry keeps only its conversation id.
    """
    stored = event.get('classifier')
    if stored is None:
        return event
    if not isinstance(stored, dict):
        stored = {}
    classifier = {field: stored[field] for field in _CLASSIFIER_FIELDS if field in stored}
    entries = stored.get('evidence')
    entries = entries if isinstance(entries, list) else []
    ids = [entry.get('conversation_id') for entry in entries if isinstance(entry, dict)]
    classifier['evidence'] = [
        {'conversation_id': id_} for id_ in ids if isinstance(id_, str) and _CONVERSATION_ID.fullmatch(id_)
    ]
    return {**event, 'classifier': classifier}
