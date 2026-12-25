"""What support may read of a stored fair-use event."""

from collections.abc import Iterable
import logging
import time
from typing import Any

from database import conversations as conversations_db
from database.conversation_disclosure import disclose
from utils.conversations import media_disclosure

logger = logging.getLogger(__name__)

# Each check reads a conversation and its recordings. Titles past either limit are left out.
EVIDENCE_CHECK_LIMIT = 50
EVIDENCE_CHECK_SECONDS = 10.0

# The classifier's own output that is not text about a conversation.
_CLASSIFIER_FIELDS = ('misuse_score', 'usage_type', 'confidence', 'model', 'prompt_version')


def _fully_visible(uid: str, conversation_id: str) -> bool:
    """Whether nothing in the conversation, or in the one it was merged into, was deleted."""
    try:
        row = conversations_db.get_sync_redirected_conversation(uid, conversation_id)
        if not row or not media_disclosure.is_visible(uid, row.get('id'), row):
            return False
        # A reduced view has lost its title because the title may describe the deleted part.
        return media_disclosure.project_card(uid, row['id'], row) is row and disclose(uid, row).row is row
    except Exception as e:
        logger.warning('fair_use evidence left out: check failed (%s)', type(e).__name__)
        return False


def _evidence(event: dict[str, Any]) -> list[dict[str, Any]]:
    classifier = event.get('classifier')
    entries = classifier.get('evidence') if isinstance(classifier, dict) else None
    if not isinstance(entries, list):
        return []
    return [
        entry
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get('conversation_id'), str) and entry['conversation_id']
    ]


def disclosed_events(uid: str, events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Leave out what the classifier wrote about conversations the owner deleted.

    It reads more conversations than it lists as evidence, and the event does not say which, so
    ``reasoning`` and each entry's ``reason`` can quote a deleted one and are never returned.
    """
    events = list(events)
    ids = dict.fromkeys(entry['conversation_id'] for event in events for entry in _evidence(event))
    deadline = time.monotonic() + EVIDENCE_CHECK_SECONDS
    visible = {
        conversation_id
        for conversation_id in list(ids)[:EVIDENCE_CHECK_LIMIT]
        if time.monotonic() < deadline and _fully_visible(uid, conversation_id)
    }
    disclosed: list[dict[str, Any]] = []
    for event in events:
        if event.get('classifier') is None:
            disclosed.append(event)
            continue
        stored = event['classifier'] if isinstance(event['classifier'], dict) else {}
        classifier = {field: stored[field] for field in _CLASSIFIER_FIELDS if field in stored}
        classifier['evidence'] = [
            {'conversation_id': entry['conversation_id'], 'title': entry.get('title')}
            for entry in _evidence(event)
            if entry['conversation_id'] in visible
        ]
        disclosed.append({**event, 'classifier': classifier})
    return disclosed
