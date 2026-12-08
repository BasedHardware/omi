"""The sample conversation a new owner finds on Home when they skipped recording their own first one.

``POST /v1/onboarding/seed-conversation`` writes it once per account. It is a finished conversation built
from fixed copy: no audio, no LLM, no memories, no tasks in the owner's task list, no push or email.

Marker: ``external_data.onboarding_sample`` (``MARKER_VERSION``) on the row, with ``source`` ``onboarding``.
``external_data`` survives the ``Conversation`` model round trip, so every reader can recognize the sample
from a stored dict or a model. Released apps decode an unknown source to null and ignore the marker.

Pure: no IO.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from database.document_ids import document_id_from_seed

MARKER_FIELD = 'onboarding_sample'
MARKER_VERSION = 'v1'
# Only app builds that render the sample send this in the request body (`{"client": "seed_v1"}`).
# Released builds post an empty body, which never creates anything.
CLIENT_MARKER = 'seed_v1'
# Omi flag store rule (server-only). Missing or inactive: the route creates nothing.
ONBOARDING_SAMPLE_FLAG_KEY = 'onboarding-sample-conversation'

TITLE = 'Your first day with Omi'
OVERVIEW = (
    'This is a sample conversation. When your Omi is on, it listens while you talk. '
    'A few minutes after you stop, a summary like this one appears on Home, with any tasks Omi found.'
)
ACTION_ITEM = 'Wear your Omi today and have your first real conversation'
TRANSCRIPT = (
    'This is a sample, so you can see what Omi makes from a conversation.',
    'Keep your Omi on and talk as you normally do.',
    'A few minutes after you stop talking, the summary and any tasks show up on Home.',
)
_SECONDS_PER_LINE = 4


def conversation_id(uid: str) -> str:
    """One deterministic id per account, so a retry or a second device lands on the same row."""
    return document_id_from_seed(f'onboarding-sample-{MARKER_VERSION}:{uid}')


def is_onboarding_sample(conversation: Any) -> bool:
    """Whether a stored row (dict) or a ``Conversation`` is the onboarding sample."""
    if conversation is None:
        return False
    external = (
        conversation.get('external_data')
        if isinstance(conversation, Mapping)
        else getattr(conversation, 'external_data', None)
    )
    return isinstance(external, Mapping) and bool(external.get(MARKER_FIELD))


def build(uid: str, now: datetime) -> dict[str, Any]:
    """The finished sample row, ready for the lifecycle writer. ``now`` must be timezone-aware."""
    duration = len(TRANSCRIPT) * _SECONDS_PER_LINE
    started_at = now - timedelta(seconds=duration)
    segments = [
        {
            'id': f'onboarding-sample-{index}',
            'text': text,
            'speaker': 'SPEAKER_00',
            'speaker_id': 0,
            'is_user': False,
            'start': float(index * _SECONDS_PER_LINE),
            'end': float((index + 1) * _SECONDS_PER_LINE),
        }
        for index, text in enumerate(TRANSCRIPT)
    ]
    return {
        'id': conversation_id(uid),
        'created_at': now,
        'started_at': started_at,
        'finished_at': now,
        'status': 'completed',
        'discarded': False,
        'source': 'onboarding',
        'language': 'en',
        'external_data': {MARKER_FIELD: MARKER_VERSION},
        'structured': {
            'title': TITLE,
            'overview': OVERVIEW,
            'emoji': '👋',
            'category': 'other',
            'action_items': [{'description': ACTION_ITEM, 'completed': False, 'created_at': now}],
            'events': [],
        },
        'transcript_segments': segments,
    }
