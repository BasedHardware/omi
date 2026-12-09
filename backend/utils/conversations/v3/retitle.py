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
"""

from typing import Any

from utils.conversations import quality_text
from utils.conversations.admission import fragment_title, user_curated
from utils.conversations.v3 import late_absorb
from utils.conversations.v3.word_floor import MIN_HOME_WORDS

GROWTH = 3


def stale_title(title: Any) -> bool:
    """An empty, placeholder (``quality_text.placeholder_title``) or fragment (``admission.fragment_title``) title."""
    text = str(title or '').strip()
    return not text or quality_text.placeholder_title(text) or fragment_title(text)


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
