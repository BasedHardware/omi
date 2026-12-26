"""People this conversation names: calendar attendees and spoken names.

Suggestion evidence only. It orders the people a "Who is this?" card offers;
it never labels a segment, enrolls a voice or creates a person, and a manual
answer remains the only way a name reaches the transcript (SCA-5294).
"""

import os
import re
from typing import Any, Mapping, Sequence

from utils.llm.known_spellings import SINGLE_TOKEN_NOISE, trusted_people_spellings

MAX_NAMED_PEOPLE = 5
_MAX_TRANSCRIPT_CHARACTERS = 64000


def enabled() -> bool:
    """Ops kill switch: false restores whole-name mentions for recurring voices only."""
    return os.getenv('SPEAKER_NAME_EVIDENCE_SUGGESTIONS', 'true').lower() == 'true'


def _mentions(text: str, name: str) -> int:
    return len(re.findall(r'(?<!\w)' + re.escape(name.casefold()) + r'(?!\w)', text))


def _first_name(name: str) -> str:
    token = name.split()[0] if name.split() else ''
    return token if token.isalpha() and len(token) >= 3 and token.casefold() not in SINGLE_TOKEN_NOISE else ''


def _expected_calendar(context: Any) -> list[Any]:
    """Invitees only: screen listings and call tiles are observations, not calendar evidence."""
    if not isinstance(context, Mapping):
        return []
    sources = context.get('participant_sources')
    if isinstance(sources, Mapping):
        participants = sources.get('expected_calendar') or []
    elif context.get('calendar_source') == 'screen_activity':
        participants = []
    else:
        participants = context.get('participants') or []
    return [p.get('name') for p in participants if isinstance(p, Mapping)]


def calendar_names(conversation: Mapping[str, Any]) -> set[str]:
    """Casefolded invitee names stored on the conversation's linked event or meeting context."""
    names: list[Any] = list((conversation.get('calendar_event') or {}).get('attendees') or [])
    names += _expected_calendar(conversation.get('calendar_meeting_context'))
    names += _expected_calendar((conversation.get('external_data') or {}).get('calendar_meeting_context'))
    return {' '.join(name.split()).casefold() for name in names if isinstance(name, str) and name.strip()}


def named_people(
    conversation: Mapping[str, Any], stored_people: Sequence[Mapping[str, Any]], *, extended: bool = True
) -> list[str]:
    """Person ids this conversation names, best evidence first.

    ``extended=False`` is the whole-name transcript match alone, in roster order.
    Extended adds calendar attendees and a first name that only one trusted
    person carries, and ranks a person both invited and spoken to first.
    """
    segments = conversation.get('transcript_segments') or []
    text = ' '.join(s.get('text') or '' for s in segments[:2000])[:_MAX_TRANSCRIPT_CHARACTERS].casefold()
    trusted = []
    for person in stored_people[:200]:
        spelling = trusted_people_spellings([person])
        if spelling and person.get('id'):
            trusted.append((person['id'], spelling[0]['name']))
    if not extended:
        return [pid for pid, name in trusted if _mentions(text, name)][:MAX_NAMED_PEOPLE]
    firsts = [_first_name(name).casefold() for _, name in trusted]
    unique_first = {first for first in firsts if first and firsts.count(first) == 1}
    invited = calendar_names(conversation)
    invited_firsts = {name.split()[0] for name in invited if name.split()}
    scored = []
    for index, (pid, name) in enumerate(trusted):
        first = _first_name(name).casefold()
        spoken = _mentions(text, name) or (_mentions(text, first) if first in unique_first else 0)
        attendee = name.casefold() in invited or (first in unique_first and first in invited_firsts)
        score = 2 * attendee + min(spoken, 2)
        if score:
            scored.append((-score, index, pid))
    return [pid for _, _, pid in sorted(scored)][:MAX_NAMED_PEOPLE]
