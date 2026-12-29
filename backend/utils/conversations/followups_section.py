"""Unattributed "Follow-ups mentioned" notes section (H19 Arm A) and the voice-work task rule (H12).

Both ride the per-conversation ``quality_rules`` (``quality_levers.notes_inputs``), so cards without them keep their
prompt bytes. The follow-ups section is note text only: it writes no task rows, memories or notifications, and it
never attributes a follow-up to anyone. ``enforce`` drops the section from any card the rule was not sent for
(media, background, below the Home word minimum, or the guard off), keeps at most ``MAX_FOLLOWUPS`` bullets and
drops a bullet written in the second person. Pure: no IO.

Dictation to an agent or software (``voice_work``) gets no follow-ups section
(``CONVERSATIONS_V3_FOLLOWUPS_SKIP_DICTATION``, default on): what the owner already told an agent needs no follow-up
(David, 2026-12-14). The section keeps only commitments said between people; the voice-work task rule (H12) stays.
"""

from __future__ import annotations

import re
from typing import Any

from config.conversations_v3 import followups_skip_dictation_enabled
from utils.conversations.v3.policy import field
from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS, MIN_HOME_WORDS, text_word_count

HEADING = 'Follow-ups mentioned'
MAX_FOLLOWUPS = 5
PASSIVE_KINDS = frozenset({'media', 'background', 'bystander', 'noise'})
PASSIVE_CONTENT_KINDS = frozenset({'media', 'noise'})

FOLLOWUPS_RULE = (
    f'FOLLOW-UPS MENTIONED: when the transcript contains concrete requests, promises or open follow-ups, end the '
    f'note with one section headed exactly "{HEADING}" listing at most {MAX_FOLLOWUPS} short "- " bullets. Write '
    'each one without attributing it to anyone ("Follow up on the supplier quote", "Check the shipping date", '
    '"Someone agreed to send the draft"); never write "you", "your", a name or "the owner" in this section. It '
    'records what was said only: it is not a task list and adds nothing to action_items. Leave the section out '
    'entirely when there is nothing concrete. It does not count toward the section target.'
)
VOICE_WORK_FOLLOWUPS_RULE = (
    ' Instructions dictated to an AI assistant, agent or software tool are not follow-ups; list only what the '
    'speaker said they would do later.'
)


def is_english_language(code: Any) -> bool:
    """True for English (or unset) output languages where the English heading & filters apply."""
    text = str(code or '').strip().casefold().replace('_', '-')
    return not text or text == 'en' or text == 'english' or text.startswith('en-')


def filter_rules_for_language(quality_rules: Any, response_language: Any) -> str:
    """Strip the English-only follow-ups rule when ``response_language`` is not English."""
    text = str(quality_rules or '')
    if not text or is_english_language(response_language):
        return text
    for block in (FOLLOWUPS_RULE + VOICE_WORK_FOLLOWUPS_RULE, FOLLOWUPS_RULE):
        text = text.replace(block, '')
    return ' '.join(text.split())


SECOND_PERSON = re.compile(r"\b(?:you|your|yours|yourself|yourselves|you're|you'll|you've|you'd)\b", re.IGNORECASE)
_BULLET = re.compile(r'^\s*(?:[-*•]|\d+[.)])\s+')
_NAMED_SUBJECT = re.compile(
    r'^\s*(?:[-*•]|\d+[.)])\s+([A-Z][a-z]{2,})(?:\s+[A-Z][a-z]{2,})?\s+'
    r'(?:will|agreed|promised|needs|should|plans|offered|committed|is\s+going|'
    r'said|mentioned|noted|told|asked|confirmed|suggested|proposed|requested|wants|intends|expects)\b'
)
_GENERIC_SUBJECTS = frozenset(
    {
        'someone',
        'somebody',
        'anyone',
        'everyone',
        'they',
        'team',
        'staff',
        'support',
        'engineering',
        'design',
        'sales',
        'legal',
        'finance',
        'ops',
        'management',
        'leadership',
        'product',
        'marketing',
    }
)
_PROPER_NOUN = re.compile(r'\b([A-Z][A-Za-z]{2,})\b')
_CALENDAR_WORDS = frozenset(
    {
        'monday',
        'tuesday',
        'wednesday',
        'thursday',
        'friday',
        'saturday',
        'sunday',
        'january',
        'february',
        'march',
        'april',
        'may',
        'june',
        'july',
        'august',
        'september',
        'october',
        'november',
        'december',
    }
)


def eligible(conversation: Any) -> bool:
    """A participating card at or above the Home word minimum (never media, background or a fragment)."""
    if field(conversation, 'kind') in PASSIVE_KINDS or field(conversation, 'content_kind') in PASSIVE_CONTENT_KINDS:
        return False
    if field(conversation, 'home_hidden_reason') in BELOW_MINIMUM_REASONS:
        return False
    words = sum(text_word_count(str(field(s, 'text') or '')) for s in field(conversation, 'transcript_segments') or ())
    return words >= MIN_HOME_WORDS


def rules(conversation: Any) -> str:
    """The extra writer rules for this card: '' when it gets neither."""
    from utils.llm.conversation_notes_prompts import VOICE_WORK_ACTION_ITEM_RULE

    voice_work = field(conversation, 'kind') == 'voice_work'
    parts = [VOICE_WORK_ACTION_ITEM_RULE] if voice_work else []
    if eligible(conversation) and not (voice_work and followups_skip_dictation_enabled()):
        parts.append(FOLLOWUPS_RULE + (VOICE_WORK_FOLLOWUPS_RULE if voice_work else ''))
    return ' '.join(parts)


def _is_followups(section: Any) -> bool:
    return ' '.join(str(field(section, 'heading') or '').replace('-', ' ').split()).casefold().rstrip(':') == (
        HEADING.replace('-', ' ').casefold()
    )


def _has_named_subject(line: str) -> bool:
    match = _NAMED_SUBJECT.match(line)
    return bool(match and match.group(1).casefold() not in _GENERIC_SUBJECTS)


def _has_ungrounded_proper_noun(line: str, transcript_lower: str | None) -> bool:
    if not transcript_lower:
        return False
    body = _BULLET.sub('', line, count=1).strip()
    parts = body.split(None, 1)
    tail = parts[1] if len(parts) > 1 else ''
    for token in _PROPER_NOUN.findall(tail):
        if token.isupper():
            continue
        low = token.casefold()
        if low in _CALENDAR_WORDS or low in _GENERIC_SUBJECTS:
            continue
        if low not in transcript_lower:
            return True
    return False


def _bullets(body: str, transcript: str | None = None) -> list[str]:
    lines = [line.strip() for line in str(body or '').splitlines() if line.strip()]
    transcript_lower = transcript.casefold() if isinstance(transcript, str) and transcript.strip() else None
    kept = [
        line
        for line in lines
        if _BULLET.match(line)
        and not SECOND_PERSON.search(line)
        and not _has_named_subject(line)
        and not _has_ungrounded_proper_noun(line, transcript_lower)
    ]
    return kept[:MAX_FOLLOWUPS]


def enforce(structured: Any, quality_rules: Any, *, transcript: str | None = None) -> Any:
    """Apply the follow-ups contract to the notes in place; other sections are untouched."""
    sections = list(getattr(structured, 'sections', None) or ())
    if not any(_is_followups(section) for section in sections):
        return structured
    allowed = FOLLOWUPS_RULE in str(quality_rules or '')
    kept = []
    for section in sections:
        if not _is_followups(section):
            kept.append(section)
            continue
        bullets = _bullets(section.body_markdown, transcript=transcript) if allowed else []
        if bullets:
            section.body_markdown = '\n'.join(bullets)
            kept.append(section)
    structured.sections = kept
    return structured
