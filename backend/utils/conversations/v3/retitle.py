"""A published card still named by a placeholder or fragment title takes its notes title once late speech grows it.

The outline names a card from the speech it has when it publishes. A card published from a fragment ("Unclear
speech", "Recording · 9:41", an empty title) keeps that locked name even after late speech (``late_absorb``) grows it
into a real conversation. When a rebuild grows such a card to ``GROWTH`` times its stored words and at least
``MIN_HOME_WORDS``, ``unlock_stale`` clears ``title_locked`` on the rebuilt row and owes it a notes rewrite. The
notes pass then keeps its own title (``process_conversation._get_structured`` applies a stored title only while it
is locked, and ``quality_levers.synthesized_title`` swaps a stale notes title for a valid proposal), and settlement
locks the title again. Only ``title_locked`` changes: the outline input, prompt and cache keys are untouched.

The rewrite is a counted late rewrite (``late_absorb.count_rewrite``), so ``late_absorb.MAX_REWRITES`` bounds it; a
card that has spent both, a user title, a user-curated card and a card with a real title are never unlocked.

``polishes`` is the narrower first-notes case: the notes pass that settles a card (``writing`` -> ``done``, before any
late rewrite) may replace its locked outline title when that title is stale or ``compound_title``. Home shows the
outline title at once. On substantial cards, the first notes can also correct a contradicted title.

``CONVERSATIONS_V3_RETITLE_LANG_MISMATCH`` (default on) adds two corrections to ``contradicted``. A title naming a
language the card is not in ("Brief Japanese exchange" on an English talk) is also corrected by a late rewrite, and new
speech on such a card owes one. A title that repeats a neighbouring card's (``mark_repeats``) takes the first notes'
own title. Both use the title the notes call already proposes.
"""

import re
from datetime import timedelta
from typing import Any

from config.refactor_modes import default_on
from utils.conversations import quality_text
from utils.conversations.admission import fragment_title, user_curated
from utils.conversations.v3 import late_absorb
from utils.conversations.v3.policy import field
from utils.conversations.v3.pre_filter import normalize
from utils.conversations.v3.word_floor import MIN_HOME_WORDS
from utils.summary_quality import content_units

NOTES_RETITLE_ENV = 'CONVERSATIONS_V3_NOTES_RETITLE'

LANG_MISMATCH_ENV = 'CONVERSATIONS_V3_RETITLE_LANG_MISMATCH'
REPEATS_FIELD = 'v3_title_repeats'

GROWTH = 3
# Cards this close to one another must not share a title: the margin of stored cards a builder pass reads.
REPEAT_REACH = timedelta(minutes=20)
_LANGUAGES = {
    'japanese': {'ja'},
    'chinese': {'zh', 'yue', 'cmn', 'wuu'},
    'mandarin': {'zh', 'cmn'},
    'cantonese': {'zh', 'yue'},
    'korean': {'ko'},
    'thai': {'th'},
    'vietnamese': {'vi'},
    'hindi': {'hi'},
    'arabic': {'ar'},
    'russian': {'ru'},
    'norwegian': {'no', 'nb', 'nn'},
    'swedish': {'sv'},
    'danish': {'da'},
    'dutch': {'nl'},
    'german': {'de'},
    'french': {'fr'},
    'spanish': {'es'},
    'portuguese': {'pt'},
    'italian': {'it'},
    'english': {'en'},
}


def stale_title(title: Any) -> bool:
    """An empty, placeholder (``quality_text.placeholder_title``) or fragment (``admission.fragment_title``) title."""
    text = str(title or '').strip()
    return not text or quality_text.placeholder_title(text) or fragment_title(text)


# A top-level join between subjects: "and", "&" or "+" between spaces, or a slash, semicolon or comma.
_JOIN = re.compile(r'\s+(?:and|&|\+)\s+|\s*[/;,]\s*', re.IGNORECASE)


def compound_title(title: Any) -> bool:
    """A title gluing two subjects: at least two of its joined parts hold two or more words each.

    Conservative so single-subject titles keep their name: "Budget and Timeline Review", "Pros and Cons of Remote
    Work" and "Paris, Rome, and Berlin Trip" are not compound; "Grocery Plans and Car Repair Quote" is.
    """
    return sum(len(part.split()) >= 2 for part in _JOIN.split(str(title or '').strip())) >= 2


_FILLER = frozenset(
    "about after before from into that their this with your brief conversation discussion meeting notes planning review update".split()
)


def _topics(text: str) -> set[str]:
    return {word for word in quality_text.tokens(text) if len(word) >= 4 and word not in _FILLER}


# What a language-naming title calls the speech itself; not a topic the notes could share.
_SPEECH_WORDS = frozenset('exchange phrases speech talk words'.split())


def _corrections_enabled() -> bool:
    """Off with either switch, so a rollback never buys a rewrite ``contradicted`` would then refuse."""
    return default_on(NOTES_RETITLE_ENV) and default_on(LANG_MISMATCH_ENV)


def language_mismatch(card: Any, title: Any, overview: str) -> bool:
    """``title`` names a language other than the card's, and shares no topic with the notes ``overview``."""
    language = str(field(card, 'language') or '').lower().replace('_', '-').split('-')[0]
    topics = _topics(str(title or ''))
    named = [_LANGUAGES[word] for word in topics if word in _LANGUAGES]
    return bool(
        named
        and overview
        and language not in {'', 'multi'}
        and not any(language in codes for codes in named)
        and not (topics - _SPEECH_WORDS) & _topics(overview)
        and _corrections_enabled()
    )


def contradicted(card: Any, current: str, proposed: str, overview: str, *, units: int | None = None) -> bool:
    """Prefer the title generated alongside the first full notes only when those notes support it.

    The existing notes call already proposes a title. Never buy a second inference or touch a user's edit.
    """
    if not overview or not default_on(NOTES_RETITLE_ENV) or not _writing_notes(card):
        return False
    first = first_notes(card)
    mismatch = language_mismatch(card, current, overview)
    if not first and not mismatch:
        return False
    if units is None:
        units = content_units(field(card, 'transcript_segments') or ())
    if units < MIN_HOME_WORDS or stale_title(proposed):
        return False
    notes = _topics(overview)
    if mismatch or (first and field(card, REPEATS_FIELD) and _corrections_enabled()):
        return normalize(proposed) != normalize(current) and bool(_topics(proposed) & notes)
    old = _topics(current)
    # A short kana-only title may have no four-character tokens. Require support in the new notes.
    kana = bool(re.search(r'[ぁ-ヿ]', current)) and not re.search(r'[ぁ-ヿ]', overview)
    return bool((old or kana) and not old & notes and _topics(proposed) & notes)


def first_notes(card: Any) -> bool:
    return _writing_notes(card) and not field(card, 'v3_rewrites')


def _writing_notes(card: Any) -> bool:
    return bool(
        field(card, 'tile_state') == 'writing'
        and not str(field(card, 'user_title') or '').strip()
        and not user_curated(card)
    )


def polishes(card: Any, current: Any) -> bool:
    """The first notes pass that settles ``card`` may replace its locked outline title ``current``.

    Only while the card is ``writing`` its first notes (no late rewrite counted), with no user title, not
    user-curated, and only a stale or compound title.
    """
    return first_notes(card) and (stale_title(current) or compound_title(current))


def unlock_stale(prior, row, before, words, now) -> bool:
    """Unlock the title of rebuilt ``row`` when its published card ``prior`` (``before`` stored words) qualifies.

    ``row`` now holds ``words``. True means ``title_locked`` was cleared on ``row`` and the caller owes it a notes
    rewrite; ``row`` is unchanged otherwise. New speech on a card whose title names the wrong language
    (``language_mismatch``) also owes the rewrite, but keeps its lock: ``contradicted`` replaces a locked title only
    when the new notes support another.
    """
    if not prior or prior.get('deleted') or not prior.get('title_locked') or not prior.get('finished_at'):
        return False
    if not row.get('title_locked') or row.get('home_hidden'):
        return False
    if any(str(card.get('user_title') or '').strip() or user_curated(card) for card in (prior, row)):
        return False
    structured = prior.get('structured') or {}
    stale = stale_title(structured.get('title'))
    if not stale and not language_mismatch(prior, structured.get('title'), structured.get('overview') or ''):
        return False
    if int(prior.get('v3_rewrites') or 0) >= late_absorb.MAX_REWRITES:
        return False
    if words < MIN_HOME_WORDS or (words < GROWTH * before if stale else words <= before):
        return False
    age = now - prior['finished_at']
    if not age.total_seconds() >= 0 or age > late_absorb.FRESH:
        return False
    if stale:
        row['title_locked'] = False
    return True


def mark_repeats(rows, existing):
    """Mark each card of this pass still owed its first notes whose title a visible card within ``REPEAT_REACH``
    already has. Of two such cards in one pass only the later is marked, so one keeps the title."""
    from database.conversations import is_visible_conversation

    def key(card):
        title = str((card.get('structured') or {}).get('title') or '')
        return '' if stale_title(title) else normalize(title)

    def owed(card):
        pending = card.get('v3_process_pending') or card.get('v3_backfill_process_pending')
        return bool(pending and card.get('title_locked') and first_notes(card))

    enabled = _corrections_enabled()
    planned = {row.get('id') for row in rows}
    shown = [
        (key(card), card)
        for card in [*rows, *(card for cid, card in (existing or {}).items() if cid not in planned)]
        if card.get('started_at')
        and card.get('finished_at')
        and is_visible_conversation(card, presentation=True, hide_home=True)
    ]
    for title, row in shown:
        if row.get('id') not in planned:
            continue
        repeats = bool(enabled and title and owed(row)) and any(
            title == other_title
            and other is not row
            and other['started_at'] - REPEAT_REACH <= row['finished_at']
            and row['started_at'] <= other['finished_at'] + REPEAT_REACH
            and (not owed(other) or (other['started_at'], str(other['id'])) < (row['started_at'], str(row['id'])))
            for other_title, other in shown
        )
        if repeats or row.get(REPEATS_FIELD):
            row[REPEATS_FIELD] = repeats
    return rows
