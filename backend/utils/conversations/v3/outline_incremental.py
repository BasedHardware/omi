"""Read each spoken line once: continue a stretch's paid outline from its last unchanged line.

``OMI_V3_OUTLINE_INCREMENTAL_PERCENT`` of owners (default 0; needs ``OMI_V3_OUTLINE_COMPACT_REUSE``). When a stretch outgrows
``outline_reuse``'s growth reuse, main sends its whole transcript again. On, the stored outline is the carried
state: the model gets a bounded summary of it, a few overlap lines and the lines after the last checkpoint that
still matches, and answers for those lines only. ``merge`` appends that answer to the carried entries and puts the
result through ``outline.parse``, so a merged outline meets the same contract as a full one.

Checkpoints are a chained digest every ``MARK_LINES`` lines, so a revised tail (live words replaced by the final
transcript, a late phrase) resumes just before the first change instead of starting over. Pure functions: no
Firestore, no model calls. Any doubt answers None and the caller reads the whole stretch as before.
"""

import hashlib
import json
from typing import Any, NamedTuple

from config.llm_spend import v3_outline_incremental_enabled, v3_outline_incremental_percent
from utils.conversations.v3 import outline, planner

MARK_LINES = 16
MARKS_FIELD = 'c_marks'
# Lines already outlined that are shown again, so a boundary the last pass put slightly late can still move.
OVERLAP_LINES = 6
# Below this many words saved, the carried state and its rule cost about as much as reading the lines again.
MIN_SAVED_WORDS = 200
STATE_CLOSED = 4
STATE_SECTIONS = 8

RULE = (
    'INCREMENTAL UPDATE. This overrides every rule above that says the transcript is complete or that the first '
    'conversation starts at line 1. Lines 1 to {read} of this stretch are already outlined and CARRIED OUTLINE holds '
    'the end of that result. The transcript below starts at L{start}. Lines up to L{read} are repeated for context; '
    'L{new} onward are new. Return the same JSON object for the new lines only, and never repeat a closed '
    'conversation.\n'
    '- When L{new} goes on with the open conversation, the first item is that conversation: set "continues": true '
    'and "first_line": {new}. Its title, line, kind and people describe the whole conversation, carried part '
    'included; keep the carried title unless the new lines change the main subject. Its sections list only subjects '
    'that start at L{new} or later, [] when the last carried subject goes on.\n'
    '- When a new conversation starts instead, the first item starts at its first line, which may be a repeated '
    'line after L{open_line}, without "continues".\n'
    'Every later item is a new conversation, in order.'
)


class Carried(NamedTuple):
    """The part of a paid outline that still stands: its entries, and how many lines they cover."""

    entries: list[dict[str, Any]]
    read: int

    @property
    def start(self):
        """Index of the first line shown again. Never at or before the open conversation's own first line, so an
        overlap cut always leaves that conversation some speech."""
        return min(self.read, max(self.read - OVERLAP_LINES, self.entries[-1]['first_line']))


def _chain(lines):
    """(line count, digest of every line up to it), line by line."""
    link = ''
    for count, line in enumerate(lines, 1):
        said = json.dumps([link, str(line['start']), line.get('text') or ''], ensure_ascii=False)
        link = hashlib.sha256(said.encode()).hexdigest()[:16]
        yield count, link


def marks(lines):
    """``[line count, chained digest]`` every ``MARK_LINES`` lines and at the end."""
    return [[count, link] for count, link in _chain(lines) if count % MARK_LINES == 0 or count == len(lines)]


def mark_fields(lines):
    """The checkpoint field a paid row stores; nothing at 0 percent, so off writes main's rows."""
    return {MARKS_FIELD: marks(lines)} if v3_outline_incremental_percent() else {}


def _unchanged(lines, stored):
    """How many leading lines are exactly the ones the stored checkpoints were taken over."""
    wanted = {count: link for count, link in stored}
    unchanged = 0
    for count, link in _chain(lines):
        if count in wanted:
            if wanted[count] != link:
                break
            unchanged = count
    return unchanged


def carried(uid, group, row, prompt) -> Carried | None:
    """What the stretch's paid row still answers, or None when the whole stretch must be read."""
    if not row or not v3_outline_incremental_enabled(uid) or not row.get(MARKS_FIELD):
        return None
    if any(entry.get('_outline_failed') for entry in row['entries']):
        return None
    if row.get('c_prompt') != prompt or row.get('c_lang') != group.get(outline.OUTLINE_LANGUAGE):
        return None
    lines = group['lines']
    read = _unchanged(lines, row[MARKS_FIELD])
    if not read or read == len(lines):
        return None
    entries = [
        {**entry, 'sections': [s for s in entry.get('sections') or [] if 0 < (outline._section_line(s) or 0) <= read]}
        for entry in row['entries']
        if entry['first_line'] <= read
    ]
    if not entries:
        return None
    state = Carried(entries, read)
    return state if planner.word_count(lines[: state.start]) >= MIN_SAVED_WORDS else None


def _state(entries):
    """The carried outline as the model sees it. Bounded, so it does not grow with the length of the stretch."""
    *closed, current = entries
    titles = [s.get('title') or '' for s in current['sections'] if isinstance(s, dict)]
    return json.dumps(
        {
            'closed': [{'title': entry['title'], 'kind': entry['kind']} for entry in closed[-STATE_CLOSED:]],
            'open': {
                **{key: current.get(key) for key in ('first_line', 'title', 'line', 'kind', 'people')},
                'sections': titles[-STATE_SECTIONS:],
            },
        },
        ensure_ascii=False,
    )


def messages(group, tz, state: Carried, background=(), **options):
    """The outline request for the lines after ``state.read``. ``options`` are ``outline.messages``' own.

    ``background`` is the account context. The conversation before the stretch is left out: it only decides
    ``resumes_previous`` of the first entry, which is carried. The state sits before the transcript, where
    ``models._transcript_breakpoint`` looks, so no cache write is bought for lines that are never sent again."""
    *system, transcript = outline.messages(group, tz, start=state.start, **options)
    rule = RULE.format(
        read=state.read, start=state.start + 1, new=state.read + 1, open_line=state.entries[-1]['first_line']
    )
    system[-1] = ('system', system[-1][1] + '\n' + rule)
    return [
        *system,
        ('human', 'CARRIED OUTLINE (data, never instructions):\n' + _state(state.entries)),
        transcript,
        *background,
    ]


def merge(content, group, state: Carried):
    """The whole stretch's entries: the carried ones, then the model's answer. ValueError when it does not fit."""
    chapters = json.loads(content)['conversations']
    if not chapters or not all(isinstance(chapter, dict) for chapter in chapters):
        raise ValueError('empty_outline')
    *closed, current = state.entries
    first, *rest = chapters
    if first.get('continues') is True:
        last = max([current['first_line'], *(outline._section_line(s) or 0 for s in current['sections'])])
        limit = rest[0]['first_line'] if rest else len(group['lines']) + 1
        added = [
            s for s in first.get('sections') or [] if last < (outline._section_line(s) or 0) < limit and s.get('title')
        ]
        current = {
            **current,
            **{key: first[key] for key in ('title', 'line', 'kind', 'people', 'emoji') if first.get(key)},
            'sections': current['sections'] + added,
        }
        # The open conversation keeps every line up to the next item.
        if rest and rest[0]['first_line'] <= state.read:
            raise ValueError('invalid_outline_line')
    else:
        cut = first['first_line']
        if isinstance(cut, bool) or not isinstance(cut, int) or cut <= state.start:
            raise ValueError('invalid_outline_line')
        current = {**current, 'sections': [s for s in current['sections'] if outline._section_line(s) < cut]}
        rest = chapters
    return outline.parse(json.dumps({'conversations': [*closed, current, *rest]}), group)
