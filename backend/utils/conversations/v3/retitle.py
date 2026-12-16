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
"""

import re
from typing import Any

from config.refactor_modes import default_on
from utils.conversations import quality_text
from utils.conversations.admission import fragment_title, user_curated
from utils.conversations.v3 import late_absorb
from utils.conversations.v3.policy import field
from utils.conversations.v3.word_floor import MIN_HOME_WORDS
from utils.summary_quality import content_units

NOTES_RETITLE_ENV = 'CONVERSATIONS_V3_NOTES_RETITLE'

GROWTH = 3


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


def contradicted(card: Any, current: str, proposed: str, overview: str, *, units: int | None = None) -> bool:
    """Prefer the title generated alongside the first full notes only when those notes support it.

    The existing notes call already proposes a title. Never buy a second inference or touch a user's edit.
    """
    if not overview or not default_on(NOTES_RETITLE_ENV) or not first_notes(card):
        return False
    if units is None:
        units = content_units(field(card, 'transcript_segments') or ())
    if units < MIN_HOME_WORDS or stale_title(proposed):
        return False
    notes = _topics(overview)
    old = _topics(current)
    # A short kana-only title may have no four-character tokens. Require support in the new notes.
    kana = bool(re.search(r'[ぁ-ヿ]', current)) and not re.search(r'[ぁ-ヿ]', overview)
    return bool((old or kana) and not old & notes and _topics(proposed) & notes)


def first_notes(card: Any) -> bool:
    return bool(
        field(card, 'tile_state') == 'writing'
        and not field(card, 'v3_rewrites')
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
    rewrite; ``row`` is unchanged otherwise.
    """
    if not prior or prior.get('deleted') or not prior.get('title_locked') or not prior.get('finished_at'):
        return False
    if not row.get('title_locked') or row.get('home_hidden'):
        return False
    if any(str(card.get('user_title') or '').strip() or user_curated(card) for card in (prior, row)):
        return False
    if not stale_title((prior.get('structured') or {}).get('title')):
        return False
    if int(prior.get('v3_rewrites') or 0) >= late_absorb.MAX_REWRITES:
        return False
    if words < MIN_HOME_WORDS or words < GROWTH * before:
        return False
    age = now - prior['finished_at']
    if not age.total_seconds() >= 0 or age > late_absorb.FRESH:
        return False
    row['title_locked'] = False
    return True
