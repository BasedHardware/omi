"""Automatic calendar links must name the event the conversation was part of, not any event that overlaps it.

Overlap alone linked every card of an afternoon to a six-hour street event and late house chatter to a remote
sync call. Three deterministic rules, applied only where a conversation is linked automatically (never to the
discard override, which asks only whether *some* meeting overlaps):

- The most specific event wins: qualifying events rank by window overlap over window union, so a card inside
  both a two-hour museum visit and a six-hour street event links to the visit.
- An ambient block (longer than ``MAX_SPECIFIC_EVENT_SECONDS``) that the card covers less than half of is never
  linked: being somewhere during it says nothing about which conversation belongs to it.
- A remote call (the event carries a meeting link) is linked to a card that is neither a known call nor a desktop
  capture only when the transcript shares a word with the event's title or attendee names. ``is_call`` alone
  cannot decide it: call metadata runs after linking and partly derives from the linked event.

Kill switch ``CALENDAR_LINK_SPECIFICITY_ENABLED`` (default on); off restores longest-overlap linking.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Iterable, Mapping, Optional

from prometheus_client import Counter

from config.refactor_modes import default_on
from utils.conversations import quality_text
from utils.observability.reasons import CalendarLinkReason, ReasonFamily, reason_label

logger = logging.getLogger(__name__)

SPECIFICITY_ENV = 'CALENDAR_LINK_SPECIFICITY_ENABLED'
MAX_SPECIFIC_EVENT_SECONDS = 3 * 60 * 60
AMBIENT_MIN_EVENT_COVERAGE = 0.5
# Title words that name the kind of event, not this event.
_GENERIC_TITLE_WORDS = frozenset(
    'the and for with from meeting meetings call calls sync syncs biweekly weekly daily monthly standup stand '
    'chat catch catchup check checkin review update updates session discussion team intro coffee lunch '
    'dinner event invite invitation zoom meet google teams webex online virtual'.split()
)
_CONFERENCING_MARKERS = ('meet.google.com/', 'zoom.us/', 'teams.microsoft.com/', 'teams.live.com/', 'webex.com/')

REJECTED = Counter(
    'omi_calendar_link_rejected_total',
    'Overlapping calendar events not linked to a conversation because they were not specific to it',
    ['source', 'reason'],
)


def enabled() -> bool:
    return default_on(SPECIFICITY_ENV)


def _field(row: Any, name: str) -> Any:
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def specificity(overlap_seconds: float, event_seconds: float, conversation_seconds: float) -> float:
    """Overlap over union of the two windows: 1.0 when they coincide."""
    union = event_seconds + conversation_seconds - overlap_seconds
    return overlap_seconds / union if union > 0 else 0.0


def conversation_words(conversation: Any) -> set[str]:
    return {
        word
        for segment in _field(conversation, 'transcript_segments') or ()
        for word in quality_text.tokens(_field(segment, 'text'))
    }


def event_keywords(title: Any, people: Iterable[Any]) -> set[str]:
    """Words that identify this event: non-generic title words and attendee name parts (email local parts)."""
    words = {w for w in quality_text.tokens(title) if len(w) >= 4 and w not in _GENERIC_TITLE_WORDS}
    for person in people:
        text = str(person or '').split('@', 1)[0]
        words.update(w for w in quality_text.tokens(text.replace('.', ' ')) if len(w) >= 3 and not w.isdigit())
    return words


def is_remote_text(*texts: Any) -> bool:
    joined = ' '.join(str(text or '') for text in texts).casefold()
    return any(marker in joined for marker in _CONFERENCING_MARKERS)


def _call_capture(conversation: Any) -> bool:
    """A card already known to be a call, or captured on the computer the call runs on."""
    source = _field(conversation, 'source')
    return _field(conversation, 'is_call') is True or getattr(source, 'value', source) == 'desktop'


def rejection(
    conversation: Any,
    *,
    overlap_seconds: float,
    event_start: datetime,
    event_end: datetime,
    remote: bool,
    keywords: set[str],
) -> Optional[str]:
    """Why this overlapping event must not be linked to the conversation, or None to allow it."""
    event_seconds = (event_end - event_start).total_seconds()
    if event_seconds > MAX_SPECIFIC_EVENT_SECONDS and overlap_seconds / event_seconds < AMBIENT_MIN_EVENT_COVERAGE:
        return 'ambient'
    if remote and not _call_capture(conversation) and not keywords & conversation_words(conversation):
        return 'remote_unrelated'
    return None


def reject(source: str, reason: str, conversation: Any) -> None:
    REJECTED.labels(source=source, reason=reason_label(ReasonFamily.CALENDAR_LINK, reason, CalendarLinkReason)).inc()
    logger.info(
        'event=calendar_link_rejected source=%s reason=%s conversation_id=%s',
        source,
        reason,
        _field(conversation, 'id'),
    )
