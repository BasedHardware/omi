"""A closed card Firestore can no longer grow must not stop its owner's other recordings (#27655).

A closed card's stored transcript and audio lists can fill the 1 MiB document. Every pass that loads the card rebuilds
it a little larger, the commit refuses it, and nothing else in that pass is written. For the ``v3-full-cards`` owners
such a card is left exactly as stored, with its claims, and the pass commits the rest.

A commit clears ``v3_pending`` on every recording it loaded. An owed recording that feeds the card therefore stays owed
(``store.SIZE_HELD``), and the same commit puts it on the size hold list (``store.HOLD_OWED``), so that it does not
seed every pass. Its speech outside the card is planned as usual before that. It is planned again whenever a pass loads
a recording of its time or the card, and when the hold lapses, a day later.
"""

from datetime import datetime

from database.conversations_v3 import HELD_WHOLE, HOLD_REFUSED, SIZE_HELD, head_set_aside_filters
from utils.conversations.v3 import locked_append, planner, policy, receipt_copy, replaced_text, sync_repeats

_QUIET = policy.TRANSCRIPT_WAIT


def closed(ids, existing):
    """The ``ids`` that are stored, undeleted, closed cards held in one document."""
    return {
        cid
        for cid in ids
        if (card := existing.get(cid)) is not None
        and not card.get('deleted')
        and not card.get('transcript_parts_present')
        and not planner.is_unlocked(card)
    }


def split(window, card, rebuilt, recordings):
    """(owed recordings that feed ``card``, the new lines outside its audio) for the window that continues it.

    New is what the refused rebuild (``rebuilt``) added (``planner.append_dedupe``): never a line whose words another
    line shows, nor one its quality guards left out, which no later rebuild would show either. Of a line the card shows
    in part under other line breaks (``replaced_text``) only its other words are new. New speech inside the
    card's claimed audio belongs to it, because only it can play that audio. So does the End the card does not have
    yet, and everything in a card whose last transcript has now landed: its notes are still owed. Other new speech gets
    its own card, as it does when an ordinary closed card overflows (``locked_append``). A rebuild never changes the
    lines a closed card already shows."""
    lines, origin = window['lines'], card['started_at']
    repeated = replaced_text.repeats([card], recordings).get(card['id'], replaced_text.NOTHING)
    stored = sync_repeats.stored_segments(card, lines, recordings)
    on_card = planner.append_dedupe(stored, lines, recordings, answered=repeated.answered)
    kept = {segment.get('id') for segment in rebuilt['transcript_segments']}

    def new(line):
        sid = line['segment'].get('id')
        if line.get(sync_repeats.HIDDEN) or (sid and sid not in kept):
            return False
        start, end = ((line[side] - origin).total_seconds() for side in ('start', 'end'))
        return not on_card({**line['segment'], 'start': start, 'end': end}, line)

    shown = replaced_text.trim(receipt_copy.shown(lines, recordings), repeated.words)
    belongs, rest = locked_append.claimed([line for line in shown if new(line)], recordings, card['id'])
    if window.get('manual_end') and not card.get('manual_end'):
        # The recording that was ended may not be the one that spoke last.
        belongs += [shown[-1], *(line for line in lines if recordings[line['conversation_id']].get('v3_manual_end'))]
        rest = [line for line in rest if line is not shown[-1]]
    if card.get('tile_state') == 'transcribing' and not any(
        policy.transcription_pending(recordings[line['conversation_id']]) for line in lines
    ):
        belongs += lines
    owed = {line['conversation_id'] for line in belongs}
    return tuple(sorted(r for r in owed if recordings[r].get('v3_pending') and not recordings[r].get(SIZE_HELD))), rest


def _closes(window, card):
    """Whether the finished ``window`` is the end of the stored open ``card`` (by id, else by time as the plan does)."""
    if window.get(locked_append.CONTINUATION_FIELD) or window.get('existing_id'):
        return window.get('existing_id') == card['id']
    lines, start, end = window['lines'], card.get('started_at'), card.get('finished_at')
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return False
    return start <= lines[-1]['end'] and end >= lines[0]['start']


def may_hold(feeding, recordings, existing, windows):
    """Whether the card may be left: every recording in ``feeding`` may wait on the hold list.

    One that is still being captured, or that a card still open after this pass also shows, may not: its new speech
    would stop appearing. One that already waits there may go on waiting, also while it is still being captured: it was
    loaded whole for this pass, and a refusal would only stop the recordings after it. That is how an owner parked at
    one recording a pass gets on, as the next recording is not loaded and every last talk looks open. No recording may
    wait while held heads do not load with their time (``head_set_aside_filters``). A refused card parks the owner, as
    for everyone else, and that park can put the feeders of a talk that only looks open on the list (``refused``)."""
    if not feeding:
        return True
    final = [window for window in windows if window['finished'] and not window.get('_defer_lock')]
    going_on = [window for window in windows if not window['finished'] or window.get('_defer_lock')]
    open_sources = {line['conversation_id'] for window in going_on for line in window['lines']}
    for card in existing.values():
        if planner.is_unlocked(card) and not card.get('deleted') and not any(_closes(w, card) for w in final):
            open_sources.update(card.get('v3_recording_ids') or ())
    return head_set_aside_filters() and all(
        recordings[rid].get(HELD_WHOLE) or (recordings[rid].get('status') == 'completed' and rid not in open_sources)
        for rid in feeding
    )


def refuse(feeding, recordings):
    """Remember the feeders that only the look of an open talk keeps from waiting: finished, and not waiting yet."""
    for rid in feeding:
        if recordings[rid].get('status') == 'completed' and not recordings[rid].get(HELD_WHOLE):
            recordings[rid][HOLD_REFUSED] = True


def going_on(ids, existing, now):
    """Those of ``ids`` that a stored conversation still going on can reach. One that stored no word for as long as a
    transcript may take counts as ended: only a commit can close it, and a parked owner has none."""
    ends = [row.get('finished_at') for cid in ids if (row := existing.get(cid)) and planner.is_unlocked(row)]
    recent = any(isinstance(end, datetime) and now - end < _QUIET for end in ends)
    return ids if recent else ()


def refused(recordings):
    return tuple(sorted(rid for rid, recording in recordings.items() if recording.get(HOLD_REFUSED)))
