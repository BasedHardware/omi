"""A conversation that becomes a card, or is first shown, more than a day after its words were ready is saved quietly.

An account whose builder was stuck gets all its overdue cards at once when it runs again. Each would
otherwise send what a new conversation sends: a push, the person's webhooks and apps, and tasks, for
talks that are days or weeks old. Such a card takes the quiet repair mark (``v3_quiet_repair``)
instead: notes and memories are written and nothing goes out. The mark stays on the card, so its
tasks can still be made when the person asks for them.

The day is counted from when the text was ready, never from when the talk took place: a phone that
uploads an old recording late gets an ordinary card.
"""

import logging
from datetime import timedelta

from config import historical_tier
from config.conversations_v3 import SPEECH_LANDED_FIELD
from utils.conversations.v3 import policy
from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS

logger = logging.getLogger(__name__)
QUIET_FIELD = 'v3_quiet_repair'
AFTER = timedelta(days=1)
SWEEP_MAX_AGE = timedelta(days=7)


def sweep_age(row, now):
    # The planner copies the latest source landing onto the card. A delayed upload
    # must not be aged from the recording date when its words arrived later.
    try:
        ready = text_ready_at(row, ()) or policy.capture_clock(row.get('created_at'))
    except (OSError, OverflowError, ValueError):
        return None
    return now - ready if ready else None


def needs_silence(row, age):
    return age > AFTER and not row.get(QUIET_FIELD)


def text_ready_at(row, sources):
    """When the last of this card's text was ready, or None when one of its recordings does not say.

    A recording says it with the stamp of the write that stored its words. Without that stamp, it says since
    when it has waited for the builder, or when it was last written: its words are no newer than that. A repair
    of missing audio holds the card until it ends, also when it finds no new words. Words are never ready before
    they are spoken, so the end of the card is a lower bound.
    """
    ready = [policy.capture_clock(row.get('finished_at')), policy.capture_clock(row.get(SPEECH_LANDED_FIELD))]
    for source in sources:
        clocks = (
            policy.capture_clock(source.get(k)) for k in (SPEECH_LANDED_FIELD, 'v3_pending_since', '_v3_revision')
        )
        at = next((clock for clock in clocks if clock), None)
        if at is None:
            return None
        ready += [at, policy.capture_clock((source.get('record_audio_partial') or {}).get('applied_at'))]
    return max((at for at in ready if at is not None), default=None)


def first_notes(row, now, sources=()):
    """Patch the first automatic notes write. The card carries the latest landing from its builder.

    A native source already read by the writer can move that clock forward. Without a landing
    the end alone cannot distinguish a late upload from an old summary backlog.
    """
    if (
        not row.get('v3_derived')
        or row.get('v3_notes_written')
        or row.get(QUIET_FIELD)
        or row.get('v3_created_delivered_at')
        or row.get('v3_created_withheld')
        or row.get('backfilled')
        or historical_tier.is_historical(row)
        or row.get('status') == 'in_progress'
    ):
        return {}
    try:
        if not policy.capture_clock(row.get(SPEECH_LANDED_FIELD)):
            return {}
        ready = text_ready_at(row, sources)
    except (OSError, OverflowError, ValueError):
        return {}
    return {QUIET_FIELD: True} if ready and now - ready > AFTER else {}


def _announced(card):
    """Whether a finished card like this is announced: one that is hidden or under the word minimum is not."""
    return not card.get('home_hidden') and card.get('home_hidden_reason') not in BELOW_MINIMUM_REASONS


def first_owed(row, prior):
    """Whether this pass is the first to owe a stored card an announcement: it was hidden or too short until now."""
    if not prior or prior.get('v3_created_delivered_at') or prior.get('v3_created_withheld'):
        return False
    return _announced(row) and not _announced(prior)


def mark(row, prior, recordings, now):
    """Mark a card this pass finishes, or first owes an announcement, when its text has been ready for over a day."""
    if prior and (prior.get('v3_created_delivered_at') or prior.get('v3_created_withheld')):
        return
    if row.get('backfilled') or ((prior or {}).get('v3_notes_written') and not first_owed(row, prior)):
        return  # Neither owes a delivery: history never sends one, and written notes already had theirs.
    ready = text_ready_at(row, [recordings[rid] for rid in row['v3_recording_ids'] if rid in recordings])
    if ready is not None and now - ready > AFTER:
        row[QUIET_FIELD] = True


def log_saved(rows, existing):
    """How many committed cards took the mark in this pass. Counts only."""
    saved = sum(1 for row in rows if row.get(QUIET_FIELD) and not (existing.get(row['id']) or {}).get(QUIET_FIELD))
    if saved:
        logger.info('event=v3_quiet_late cards=%d', saved)
