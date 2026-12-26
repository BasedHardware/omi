"""Reuse of a stretch's paid outline instead of buying another (``OMI_V3_OUTLINE_COMPACT_REUSE``, default on).

Owns the decision ``service._outlines_by_lines`` makes before an outline model call: a stretch wholly owned by
settled cards rebuilds its outline from them, and a stretch that grew under ``GROWTH_REUSE_FACTOR`` since its outline
was paid for reuses it, re-anchored by line start time, only under the same output language and ``prompt_key``. Pure
functions over the pass's in-memory stretches and stored rows; no Firestore and no model calls.
"""

import hashlib
import json
from datetime import datetime
from typing import Any

import logging

from config.conversations_v3 import outline_tail_bleed_guard_enabled
from utils.conversations.v3 import context, outline, planner

logger = logging.getLogger(__name__)

# A stored outline is reused while its stretch has grown less than this factor in lines and in words since it was
# paid for, and fewer than this many words joined it.
GROWTH_REUSE_FACTOR = 2.0
GROWTH_REUSE_MAX_NEW_WORDS = 600
GROWTH_FIELDS = ('c_key', 'c_lines', 'c_words', 'c_lang', 'c_prompt', 'c_head')


def settled_entries(group, ownership):
    """Every line of the stretch is owned, in contiguous runs, by cards that are title-locked, carry a stored outline
    kind, and whose summary covers their whole window: outline entries rebuilt from those cards (one per card, in
    order), else None."""
    if ownership is None or not group.get('lines'):
        return None
    lines = group['lines']
    entries, owners, seen = [], [], set()
    for index, line in enumerate(lines):
        owner = ownership.owner_of(line)
        if owner is None or owner.get('deleted') or owner.get('discarded'):
            return None
        if owners and owner is owners[-1]:
            continue
        if owner['id'] in seen:
            return None
        structured = owner.get('structured') or {}
        covered = owner.get('summary_covers_through')
        finished = owner.get('finished_at')
        if not (
            owner.get('title_locked')
            and owner.get('outline_kind')
            and structured.get('title')
            and structured.get('overview')
            and covered
            and finished
            and covered >= finished
        ):
            return None
        seen.add(owner['id'])
        owners.append(owner)
        entries.append(
            {
                'first_line': index + 1,
                'title': structured.get('title') or '',
                'line': structured.get('overview') or '',
                'kind': owner.get('outline_kind'),
                'people': [],
                'sections': [{'first_line': index + 1, 'title': structured.get('title') or ''}],
                'emoji': structured.get('emoji') or '💬',
                'resumes_previous': False,
            }
        )
    if lines[0]['start'] < owners[0]['started_at'] or group['end'] > owners[-1]['finished_at']:
        return None
    return entries


def growth_anchors(group, entries):
    """Each entry's and section's first line as the start time of that line, so a later pass can re-anchor them."""
    lines = group['lines']

    def at(first_line):
        index = min(max(int(first_line or 1), 1), len(lines)) - 1
        return lines[index]['start'].isoformat()

    return [
        [at(entry.get('first_line')), [at(s.get('first_line')) for s in entry.get('sections') or []]]
        for entry in entries
    ]


def prompt_key(preceding):
    """Key of the outline instructions a stored outline was paid under: the prompt templates, the context version and
    the preceding conversation when the policy keys on it. A prompt deploy asks again; per-stretch rules (owner,
    language) do not enter it (the output language is checked on its own)."""
    templates = [
        context.CONTEXT_VERSION,
        outline.SYSTEM_PROMPT,
        outline.outline_cache_prefix(),
        outline.HARD_BOUNDARY_RULE,
        outline.SITDOWN_RULE,
        outline.COHESION_OVERRIDE,
    ]
    return hashlib.sha256(json.dumps([templates, preceding], ensure_ascii=False).encode()).hexdigest()


def _starts_a_tail(lines, paid_lines, ownership):
    """Whether speech appended since the outline was paid for is a card after a published one: the last line that
    outline read is the published card's, so reusing it would name the new card after that one."""
    if ownership is None or not outline_tail_bleed_guard_enabled():
        return False

    def published(line):
        owner = ownership.owner_of(line)
        return owner is not None and not planner.is_unlocked(owner)

    return published(lines[paid_lines - 1]) and not all(published(line) for line in lines[paid_lines:])


def growth_reuse(group, row, prompt, ownership=None):
    """The stored outline of this stretch (same stretch key and ``prompt_key``) while it has grown less than
    ``GROWTH_REUSE_FACTOR`` in lines and in words since that outline was paid for. Entries are re-anchored onto the
    current lines by their start times. Speech that starts a new card after a published one (``ownership``) is never
    a growth."""
    if not row or any(entry.get('_outline_failed') for entry in row['entries']):
        return None
    if row.get('c_prompt') != prompt:
        return None  # the prompt templates or the preceding conversation changed since it was paid for
    if row.get('c_lang') != group.get(outline.OUTLINE_LANGUAGE):
        return None  # the stretch's output language changed since the outline was paid for
    lines = group['lines']
    words = planner.word_count(lines)
    paid_lines, paid_words = max(1, row.get('c_lines') or 0), max(1, row.get('c_words') or 0)
    if len(lines) >= GROWTH_REUSE_FACTOR * paid_lines or words >= GROWTH_REUSE_FACTOR * paid_words:
        return None
    if words - paid_words >= GROWTH_REUSE_MAX_NEW_WORDS:
        return None
    if row.get('c_head') != lines_digest(lines[:paid_lines]):
        return None  # the lines it was paid for changed (a revised transcript): only an append is a growth
    if _starts_a_tail(lines, paid_lines, ownership):
        return None
    if outline_tail_bleed_guard_enabled() and group.get('finished') and len(lines) > paid_lines:
        return None  # a held open stretch that grew before finishing buys one final outline so unrelated tails split
    anchors = row.get('c_anchors') or []
    if len(anchors) != len(row['entries']):
        return None
    starts = [line['start'] for line in lines]

    def first_line(iso):
        when = datetime.fromisoformat(iso)
        for index, start in enumerate(starts):
            if start >= when:
                return index + 1
        return len(starts)

    entries, last = [], 0
    for entry, (entry_at, section_ats) in zip(row['entries'], anchors):
        first = 1 if not entries else first_line(entry_at)
        if entries and first <= last:
            continue  # the card's lines moved away: its speech stays with the previous entry
        sections = []
        for section, section_at in zip(entry.get('sections') or [], section_ats):
            sfirst = max(first, first_line(section_at))
            if sections and sfirst <= sections[-1]['first_line']:
                continue
            sections.append({**section, 'first_line': sfirst})
        entries.append({**entry, 'first_line': first, 'sections': sections})
        last = first
    return entries


def lines_digest(lines):
    """Digest of the lines an outline was paid for (start and text), so a revised transcript is never a growth."""
    said = [[str(line['start']), line.get('text') or ''] for line in lines]
    return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()


def growth_fields(group, entries, prompt, paid=None):
    """The growth baseline a stored row carries: the paid outline's (``paid``) when reused, else this stretch now."""
    if paid is not None and all(field in paid for field in GROWTH_FIELDS):
        base = {field: paid[field] for field in GROWTH_FIELDS}
    else:
        base = {
            'c_key': group['key'],
            'c_lines': len(group['lines']),
            'c_words': planner.word_count(group['lines']),
            'c_lang': group.get(outline.OUTLINE_LANGUAGE),
            'c_head': lines_digest(group['lines']),
            'c_prompt': prompt,
        }
    return {**base, 'c_anchors': growth_anchors(group, entries)}


def paid_rows(cached):
    """The newest stored row per stretch key (the cache is kept oldest first)."""
    return {row['c_key']: row for row in cached if row.get('c_key')}


def reuse(group, ownership, paid, prompt, lines_key, report) -> dict[str, Any] | None:
    """A cache hit built from the stretch's settled cards or its grown paid outline, else None."""
    entries, source = settled_entries(group, ownership), 'settled'
    if entries is None:
        entries, source = growth_reuse(group, paid, prompt, ownership), 'growth'
    if entries is None:
        return None
    report[f'outline_growth_reused_{source}'] = report.get(f'outline_growth_reused_{source}', 0) + 1
    logger.info('event=v3_outline_growth_reused source=%s lines=%d', source, len(group['lines']))
    if source == 'settled':
        return {'fingerprint': lines_key, 'entries': entries, 'settled': True}
    base = {k: paid[k] for k in GROWTH_FIELDS if k in paid} if paid else {}
    return {'fingerprint': lines_key, 'entries': entries, **base}


def row_fields(group, entries, prompt, hit):
    """The growth fields a stored row carries: a hit keeps the baseline it was stored with; a fresh model outline
    starts a new one. A settled hit carries none: its entries are copied from finished cards, never a model outline
    a later growth may re-anchor, so the stretch's next growth pays for a fresh outline."""
    if hit and hit.get('settled'):
        return {}
    return growth_fields(group, entries, prompt, hit if hit and hit.get('c_key') == group['key'] else None)


def saved_fields(group, lines_key, prompt, reuse):
    """The fields ``save_outline`` adds to a paid row: its lines key, and its growth baseline when reuse is on."""
    return lambda entries: {'lines_key': lines_key, **(growth_fields(group, entries, prompt) if reuse else {})}
