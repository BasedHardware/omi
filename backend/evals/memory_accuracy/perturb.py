"""Deterministic "pipeline" transcript: the clean script with transcription and diarization damage.

The gold labels stay the same, so the score gap between the clean and pipeline conditions is the damage
transcription and diarization do to memory quality, separated from what the prompt itself gets wrong.
This is a stand-in until consented real recordings go through the actual audio pipeline.
"""

from __future__ import annotations

import hashlib
import re

from evals.memory_accuracy.contracts import OWNER, Conversation, Day
from evals.memory_accuracy.match import name_tokens

# Common ASR confusions: (word, misheard as). Applied to roughly a third of occurrences.
HOMOPHONES = {
    'their': 'there',
    'there': 'their',
    'two': 'to',
    'four': 'for',
    'right': 'write',
    'here': 'hear',
    'week': 'weak',
    'meet': 'meat',
    'buy': 'by',
    'know': 'no',
    'eight': 'ate',
    'won': 'one',
    'hour': 'our',
    'new': 'knew',
    'sale': 'sail',
    'fifteen': 'fifty',
    'thirteen': 'thirty',
    'sixteen': 'sixty',
}
# Short words ASR tends to drop. Applied rarely, and never to numbers or negations.
DROPPABLE = {'the', 'a', 'an', 'and', 'so', 'just', 'like', 'um', 'uh', 'okay', 'oh'}
NAME_RULES = (
    ('ph', 'f'),
    ('tz', 'ts'),
    ('sch', 'sh'),
    ('y', 'i'),
    ('k', 'c'),
    ('ei', 'ie'),
    ('ie', 'ee'),
    ('aa', 'a'),
    ('ss', 's'),
    ('nn', 'n'),
    ('ll', 'l'),
    ('th', 't'),
    ('v', 'w'),
    ('z', 's'),
)
WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")


def _unit(*parts: str) -> float:
    """A stable pseudo-random number in [0, 1) for the given key."""
    value = hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()
    return int(value[:12], 16) / float(1 << 48)


def misspell_name(name: str) -> str:
    lowered = name.casefold()
    for source, target in NAME_RULES:
        if source in lowered:
            index = lowered.index(source)
            replaced = name[:index] + target + name[index + len(source) :]
            return replaced[0].upper() + replaced[1:] if name[0].isupper() else replaced
    return name[:-1] if len(name) > 4 else name


def perturb_text(text: str, *, key: str, names: set[str]) -> str:
    def replace(match: re.Match[str]) -> str:
        word = match.group(0)
        position = f'{key}:{match.start()}'
        if word in names:
            return misspell_name(word) if _unit('name', position) < 0.5 else word
        lowered = word.casefold()
        if lowered in HOMOPHONES and _unit('homophone', position) < 0.35:
            swapped = HOMOPHONES[lowered]
            return swapped.capitalize() if word[0].isupper() else swapped
        if lowered in DROPPABLE and _unit('drop', position) < 0.15:
            return ''
        return word

    damaged = re.sub(r'\s{2,}', ' ', WORD.sub(replace, text))
    damaged = re.sub(r'\s+([,.!?])', r'\1', damaged)
    damaged = re.sub(r'([,.!?]),', r'\1', damaged)
    return damaged.strip().lstrip(',').strip()


def misattributed_segment(conversation: Conversation) -> str | None:
    """The diarizer merges one contact line into the owner's cluster: the first non-owner turn next to an owner
    turn, chosen deterministically. None when the conversation has no such turn."""
    candidates = [
        segment.id
        for index, segment in enumerate(conversation.segments)
        if segment.speaker != OWNER
        and any(
            0 <= other < len(conversation.segments) and conversation.segments[other].speaker == OWNER
            for other in (index - 1, index + 1)
        )
    ]
    if not candidates:
        return None
    ranked = sorted(candidates, key=lambda segment_id: _unit('swap', conversation.id, segment_id))
    return ranked[0]


def pipeline_conversation(day: Day, conversation: Conversation) -> Conversation:
    names = name_tokens(day)
    swapped = misattributed_segment(conversation)
    segments = [
        segment.model_copy(
            update={
                'text': perturb_text(segment.text, key=f'{conversation.id}/{segment.id}', names=names) or segment.text,
                'speaker': OWNER if segment.id == swapped else segment.speaker,
            }
        )
        for segment in conversation.segments
    ]
    return conversation.model_copy(update={'segments': segments})


def pipeline_day(day: Day) -> Day:
    return day.model_copy(
        update={'conversations': [pipeline_conversation(day, conversation) for conversation in day.conversations]}
    )
