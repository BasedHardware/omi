"""Current user authority over a stored card: a leaf both the content-kind policy (``relevance_content``) and the
life-graph gate (``admission``) read, so neither imports the other's module to ask it. Pure: no IO."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from utils.conversations.owner_attribution import speaker_role_map

OWNER_FLOOR_SECONDS = 2.0


def value(row: Any, name: str, default: Any = None) -> Any:
    return row.get(name, default) if isinstance(row, Mapping) else getattr(row, name, default)


def protected_from_stored_media(conversation: Any) -> bool:
    """Current user authority outranks a pre-correction content-kind snapshot.

    Reuse P2's segment-scoped roles. A manual excerpt contributes only its own
    duration, matching the classifier's owner floor; it never labels siblings.
    No evidence IO or classification write belongs on this read boundary.
    """
    if (
        value(conversation, 'sync_relevance_user_kept')
        or value(conversation, 'has_photos')
        or value(conversation, 'photos')
        or value(conversation, 'user_title')
    ):
        return True
    segments = value(conversation, 'transcript_segments', ()) or ()
    roles = speaker_role_map(segments)
    seconds = 0.0
    for segment in segments:
        if value(segment, 'speaker_label_source') != 'manual':
            continue
        role = roles.for_segment(segment).role
        if role != 'primary_user':
            if role == 'unknown' and value(segment, 'is_user') and not value(segment, 'person_id'):
                # Conflicting/unscoped manual anchors cannot grant identity,
                # but their uncertainty is not proof of owner absence either.
                return True
            continue
        start, end = value(segment, 'start'), value(segment, 'end')
        if (
            not isinstance(start, (int, float))
            or not isinstance(end, (int, float))
            or not math.isfinite(start)
            or not math.isfinite(end)
            or end < start
        ):
            return True  # Current owner with unknown coverage is not owner absence.
        seconds += end - start
    return seconds > OWNER_FLOOR_SECONDS
