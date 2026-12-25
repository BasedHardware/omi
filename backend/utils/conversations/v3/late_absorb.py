"""Late speech joining a published card (``planner.preserve_finished_windows``) and the notes rewrites it owes.

A published card takes late speech before or inside it (``absorb_unowned``) only line to line, across pauses of at
most ``ABSORB_REACH``, or inside its own span. The first late landing that is large enough rewrites its notes
(``late_rewrite``). Sync audio often lands in several bursts: once that rewrite is spent a later burst still joins
the card, appending its transcript without a notes call, and the card earns one more rewrite only when the words
appended since its last rewrite reach ``max(SECOND_REWRITE_WORDS, SECOND_REWRITE_SHARE x card)``. The words the last
rewrite covered are stored on the card (``REWRITE_BASE_FIELD``), so the rule reads no process-local state.
"""

from datetime import timedelta

from utils.conversations.v3 import late_sync

# Late speech joins the published card after it only across pauses up to this long (``absorb_unowned``).
ABSORB_REACH = timedelta(minutes=5)
# Notes rewrites a card may take after it is published, late speech included.
MAX_REWRITES = 2
SECOND_REWRITE_WORDS = 100
SECOND_REWRITE_SHARE = 0.25
# On the card: the shown words its last counted notes rewrite read.
REWRITE_BASE_FIELD = 'v3_rewrite_base_words'
FRESH = timedelta(days=1)


def late_rewrite(*, previous_words, new_words, ended_at, now, rewrites, since_words=None):
    """Whether late words landing on a published card rewrite its notes.

    The first rewrite takes 100 new words or 10% of the card. The second takes the words appended since the first
    (``since_words``; this landing's words when unknown) reaching ``max(100, 25% of the card)``. Never a third.
    """
    if new_words <= 0 or not timedelta(0) <= now - ended_at <= FRESH:
        return False
    if rewrites == 0:
        return new_words >= 100 or new_words >= previous_words * 0.1
    since = new_words if since_words is None else since_words
    return rewrites < MAX_REWRITES and since >= max(SECOND_REWRITE_WORDS, int(SECOND_REWRITE_SHARE * previous_words))


def rewrite_inputs(prior, previous_words, unseen_words):
    """``late_rewrite``'s inputs for the card ``prior`` of ``previous_words`` once ``unseen_words`` new to its notes
    landed. Words appended since the last counted rewrite come from ``REWRITE_BASE_FIELD``; a card without it counts
    this landing only."""
    base = prior.get(REWRITE_BASE_FIELD)
    since = None if base is None else max(0, previous_words + unseen_words - base)
    return {
        'previous_words': previous_words,
        'new_words': unseen_words,
        'ended_at': prior['finished_at'],
        'rewrites': int(prior.get('v3_rewrites') or 0),
        'since_words': since,
    }


def count_rewrite(row, prior, *, counted, words):
    """Record a notes pass on ``row``: a counted rewrite adds to ``v3_rewrites`` and moves the base to ``words``."""
    row['v3_rewrites'] = int((prior or {}).get('v3_rewrites') or 0) + int(counted)
    if counted:
        row[REWRITE_BASE_FIELD] = words


def _inside(owner, line):
    start, end = owner.get('started_at'), owner.get('finished_at')
    return start is not None and end is not None and start <= line['start'] and line['end'] <= end


def absorb_unowned(owners, now, lines, recordings, *, absorbing):
    """Give each unowned line of one planned window the next published owner after it in the window.

    ``absorbing(owner, now, burst=...)`` decides which owners take late speech; a deleted or discarded owner is a
    barrier. Without ``lines`` only an owner whose first late rewrite is unspent takes speech. With ``lines`` an owner
    whose rewrite is spent takes a later burst too, and late speech reaches its owner only through pauses of at most
    ``ABSORB_REACH`` line to line, or inside the owner's own span. A pass loads only the recordings it plans, so a
    stretch can bridge half an hour that other published cards fill: unbounded, a late piece joined a card 30
    minutes after it and that card then spanned them all.
    """
    result = list(owners)
    carry, edge, keys = None, None, None
    partitions = {}
    for index in range(len(owners) - 1, -1, -1):
        owner = owners[index]
        line = lines[index] if lines is not None else None
        if owner is not None:
            carry = owner if absorbing(owner, now, burst=lines is not None) else None
            if carry is not None and recordings:
                if carry['id'] not in partitions:
                    partitions[carry['id']] = late_sync.clock_partition(carry, recordings)
                keys = partitions[carry['id']]
            edge = line['start'] if line is not None else None
        elif carry is not None:
            if line is not None and (
                (edge is not None and edge - line['end'] > ABSORB_REACH and not _inside(carry, line))
                or (recordings and not late_sync.can_prepend(keys, recordings.get(line['conversation_id'], {})))
            ):
                carry = None
                continue
            result[index] = carry
            if line is not None:
                edge = line['start']
    return result
