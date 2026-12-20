"""The conversation a user End closed, written before any of its speech is stored (reliability
experiment ``end_open_conversation``).

Baseline: a conversation row is built from stored transcript lines only. An End pressed while the speech
is still on the phone or in transcription stores its End and answers "pending"; the conversation, its
title and its summary appear when stored text lands, which is as late as transcription is.

With the experiment on, the builder pass the End wakes writes that conversation itself when

* the stored End carries live words (``live_tail``, which a phone sends and the server accepts only
  under ``live_words_cascade``) and the row attributes of the listening session's recording
  (``end_recording``, kept by the End request: ``note_recording``), and
* no conversation holds speech for that End: none carries its instant, none is still open before it,
  none overlaps the time of its words. That is judged against the rows the pass loaded and planned
  (``rows``) and then against the store (``free``): a pass woken for other work loads nothing near the
  End, and the Ends of the last ``WINDOW`` are read by every pass.

The row is an ordinary user-ended conversation: the End instant (``planner.CUT_FIELD``), the time range
of the live words, no transcript, its summary owed. Nothing else is new: the summary stage already adds an
End's live words to the notes prompt (``live_tail.for_conversation``), a user-ended row is kept whatever
its transcript holds (``policy.manual_intent``), and stored speech from before an End already joins the
row that End closed (``planner.Ownership``). Three rules complete it:

* ``planner.Ownership``: the End is the key. Every conversation its owner ended at a stored End (the row
  carries that instant, whether it was written here or built from stored text) owns the unclaimed speech
  of the stretch that End closed, whenever it lands and in whatever order. The stretch starts a little
  before the row's start (stored text is timed by another recogniser than the live words), never before
  the previous End or the end of an earlier conversation;
* ``planner.build`` lets the row's start and audio claim grow to the stored speech it is given;
* the first stored words to land owe one more summary pass that does not count as the row's one late
  rewrite (``first_stored_words``), so notes, memories and tasks rest on the stored transcript. Until
  then the row owes no conversation-created delivery (``policy.created_eligible``). The landing that
  brings the stored speech up to the End's last live word owes one more, the same way (``caught_up``):
  text lands in pieces, and the last piece completes the transcript the notes should rest on.

No word is written to a transcript, a recording row or anywhere but the stored End. A record whose stored
text never lands stays as it is: a conversation with notes and no transcript.

Off, nothing here runs: no attribute is kept with an End, no End is read by the pass, and an End with no
stored text waits for it. On without ``live_words_cascade`` no End carries live words, so the pass reads
the recent Ends, finds none to write for, and plans exactly as before.
"""

import logging
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

from database import conversations_v3 as store
from database import conversations_v3_manual_cuts as cuts_db
from utils.conversations.v3 import live_tail, manual_cuts, planner, policy
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# An End older than this is left to its stored text: by then that text has usually landed.
WINDOW = timedelta(minutes=10)
# Fewer live words than this make no conversation of their own.
MIN_WORDS = 5
# What a conversation row takes from the recording it was captured on (planner.build): no content.
COPIED = (
    'language',
    'source',
    'data_protection_level',
    'private_cloud_sync_enabled',
    'uses_custom_stt',
    'is_locked',
    'capture_time_trust',
    'sync_clock_run',
)
# A recording in one of these states is never the source of a record.
REFUSED = ('deleted', 'discarded', 'is_locked', 'uses_custom_stt')


def enabled(uid) -> bool:
    return manual_cuts.enabled(uid)


def note_recording(uid, cut_id, recording, raw_tail) -> None:
    """Keep, with the End just stored, the recording attributes its conversation would be built with.

    Called by the End request with the listening session's recording row. Never raises and never delays
    the End beyond one small write; writes nothing when the experiment is off, the End was not stored,
    it carries no live words, or the row is not a recording a conversation may be built from.
    """
    if not cut_id or raw_tail is None or not isinstance(recording, dict):
        return
    try:
        if not enabled(uid) or recording.get('recording') is not True or any(recording.get(k) for k in REFUSED):
            return
        fields = {key: recording[key] for key in COPIED if isinstance(recording.get(key), (str, bool))}
        cuts_db.note_recording(uid, cut_id, fields)
    except Exception as error:
        logger.warning('event=v3_end_record outcome=note_error exception_type=%s', type(error).__name__)


def load(uid, now) -> list[dict]:
    """The recent Ends that may still need their conversation written. Blocking: one range read.

    Empty when the experiment is off and on any fault: the pass then plans exactly as before.
    """
    try:
        if not enabled(uid):
            return []
        return cuts_db.recent_with_words(uid, now - WINDOW)
    except Exception as error:
        logger.warning('event=v3_end_record outcome=load_error exception_type=%s', type(error).__name__)
        return []


def identifier(uid, at) -> str:
    """The record's id: one per owner and End instant, so a repeated pass can never write a second."""
    return str(uuid5(NAMESPACE_URL, f'v3:{uid}:end:{_utc(at).isoformat()}'))


def _utc(at):
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _span(lines, at):
    """The time the live words cover, never past the End."""
    entries = [entry for line in lines for entry in line]
    start = datetime.fromtimestamp(min(entry[1] for entry in entries), timezone.utc)
    end = datetime.fromtimestamp(max(entry[2] for entry in entries), timezone.utc)
    start = min(start, at)
    return start, min(max(end, start), at)


def _taken(rows, at, start, silence_gap) -> str | None:
    """Why this End needs no record: a conversation already holds, or may still take, its speech.

    An open conversation counts only while this End could be the one that closes it: its last speech is
    less than ``silence_gap`` before the first live word. An open row from another time (late sync of
    old audio being built in the same pass) says nothing about this End.
    """
    for row in rows:
        if row.get('deleted'):
            continue
        cut = row.get(planner.CUT_FIELD)
        if isinstance(cut, datetime) and _utc(cut) == at:
            return 'has_conversation'
        begun, ended = row.get('started_at'), row.get('finished_at')
        if not isinstance(begun, datetime) or not isinstance(ended, datetime):
            continue
        if planner.is_unlocked(row) and _utc(begun) <= at and _utc(ended) + silence_gap > start:
            return 'open_conversation'
        if _utc(begun) <= at and _utc(ended) >= start:
            return 'overlap'
    return None


def rows(uid, ends, planned, existing, *, silence_gap=timedelta(minutes=5)) -> list[dict]:
    """The conversation rows to write for ``ends`` (``load``), given this pass's plan. Pure.

    ``planned`` is what the pass is about to commit and ``existing`` what it loaded; a planned row stands
    for its stored copy. An id that is already loaded, in any state, is never written again.
    """
    current = {**existing, **{row['id']: row for row in planned}}
    known = list(current.values())
    out = []
    for end in ends:
        at, lines, recording = _utc(end['at']), end['lines'], end['recording']
        cid = identifier(uid, at)
        words = live_tail.word_count(lines)
        start, finish = _span(lines, at)
        reason = (
            'exists' if cid in current else 'few_words' if words < MIN_WORDS else _taken(known, at, start, silence_gap)
        )
        if reason:
            logger.info('event=v3_end_record outcome=skipped reason=%s tail_words=%d', reason, words)
            continue
        row = {
            'id': cid,
            'v3_derived': True,
            'manual_end': True,
            'created_at': start,
            'started_at': start,
            'finished_at': finish,
            'source': recording.get('source') or 'omi',
            'geolocation': None,
            'language': recording.get('language'),
            'data_protection_level': recording.get('data_protection_level') or 'standard',
            'uses_custom_stt': bool(recording.get('uses_custom_stt')),
            'private_cloud_sync_enabled': bool(recording.get('private_cloud_sync_enabled')),
            'is_locked': bool(recording.get('is_locked')),
            **(
                {'capture_time_trust': 'untrusted', 'clock': 'imported'}
                if recording.get('capture_time_trust') == 'untrusted'
                else {}
            ),
            **(
                {'sync_clock_run': recording['sync_clock_run']}
                if isinstance(recording.get('sync_clock_run'), str) and recording.get('sync_clock_run')
                else {}
            ),
            'status': 'processing',
            'discarded': False,
            'kind': 'conversation',
            'outline_kind': 'conversation',
            'home_hidden_reason': 'manual_end',
            'home_hidden': False,
            'title_locked': False,
            'tile_state': 'writing',
            'v3_recording_ids': [],
            'transcript_segments': [],
            'recording_pieces': [],
            'audio_files': [],
            'structured': {'title': '', 'overview': '', 'emoji': '💬', 'sections': [], 'participants': []},
            'sync_content_revision': 1,
            'v3_process_pending': True,
            'v3_rewrites': 0,
            planner.CUT_FIELD: at,
            policy.END_RECORD: True,
            policy.END_WORDS_UNTIL: finish,
            policy.END_WORD_TIMES: sorted(
                {min((entry[1] + entry[2]) / 2, finish.timestamp()) for line in lines for entry in line}
            ),
            '_v3_claims': {},
        }
        # Counts only: the words themselves are never logged.
        logger.info('event=v3_end_record outcome=planned tail_words=%d', words)
        out.append(row)
        known.append(row)
    return out


def free(uid, row, seen, *, silence_gap=timedelta(minutes=5)) -> bool:
    """Whether the store, too, holds no conversation for the End that ``row`` (one of ``rows``) is for. Blocking.

    ``rows`` judged the End against what the pass loaded, and a pass loads only what its own work is
    near. So the store is asked for the conversations around the End (one query, no transcript; ``seen``
    are the ids the pass already judged), and then for the id itself, which a row the user has since
    deleted may still hold: writing over it would park the owner (target_exists, target_deleted).

    Unknown is not free: on a failed or incomplete read nothing is written and the End waits for a later
    pass or for its stored text, as it does without the record.
    """
    at, start = _utc(row[planner.CUT_FIELD]), _utc(row['started_at'])
    try:
        stored = store.overlapping(uid, start - silence_gap, at)
        if stored is not None:
            reason = _taken([other for other in stored if other['id'] not in seen], at, start, silence_gap)
            if reason:
                logger.info('event=v3_end_record outcome=skipped reason=stored_%s', reason)
                return False
            if store.has_stored_end(uid, at):
                logger.info('event=v3_end_record outcome=skipped reason=stored_has_conversation')
                return False
            return store.id_free(uid, row['id'])
        logger.warning('event=v3_end_record outcome=store_read_incomplete')
    except Exception as error:
        logger.warning('event=v3_end_record outcome=store_read_error exception_type=%s', type(error).__name__)
    record_fallback(component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded')
    return False


def first_stored_words(prior, stored_before: int, new_words: int) -> bool:
    """Whether this landing is the first stored speech of a record written from live words alone.

    Its notes read no stored text, so the landing is new to them whatever the live words said: it owes
    one summary pass, outside the row's one late rewrite.
    """
    return bool(prior and prior.get(policy.END_RECORD) and stored_before == 0 and new_words > 0)


# Stored text and live words are timed by different recognisers: the last stored line may end this much
# before the last live word and still be that word.
CAUGHT_UP_SLACK = timedelta(seconds=2)


def caught_up(prior, row) -> bool:
    """Whether this landing brings the stored speech of a record up to its End's last live word.

    Stored text lands in pieces (10 s batch units). The first piece owes a pass (``first_stored_words``)
    and the ordinary rule allows one late rewrite, so a longer conversation would keep notes, memories
    and tasks from its first pieces only. The landing that reaches the last word the phone showed at End
    and covers the expected live-word times owes one more pass, outside the row's one late rewrite.
    ``prior`` is the stored conversation and ``row`` the same conversation as this pass builds it; the
    service clears ``policy.END_WORDS_UNTIL`` on that landing, so the pass is owed once.
    """
    until = (prior or {}).get(policy.END_WORDS_UNTIL)
    segments = row.get('transcript_segments') or []
    if not isinstance(until, datetime) or not segments or not isinstance(row.get('started_at'), datetime):
        return False
    stored_until = _utc(row['started_at']) + timedelta(seconds=max(float(s.get('end') or 0) for s in segments))
    if stored_until < _utc(until) - CAUGHT_UP_SLACK:
        return False
    # The last chunk may arrive first. Check the live words' capture times individually, allowing
    # real pauses in the talk. Earlier records with just the end instant retain their original rule.
    expected = prior.get(policy.END_WORD_TIMES)
    return not expected or all(map(live_tail.stored_word_coverage(row), expected))
