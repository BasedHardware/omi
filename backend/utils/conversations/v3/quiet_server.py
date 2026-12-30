"""A conversation from sound the server kept itself is saved quietly when its words come over a day late.

The server had that sound when the talk ended, so only the server can be late with its words. Announcing the
card then would send a push, webhooks, apps and tasks for an old talk. It takes the quiet repair mark
(``v3_quiet_repair``) instead: notes and memories are written and nothing goes out.

The day is counted from the last sound the server stored, also when it had to leave out a part it could not
read or found the rest later (``record_audio_partial``). A file it accepted and held or parked until its release is
such sound too, in any recording: its day starts when the server accepted it, or when the sound ended if that is later.
Everything else keeps its own clock: a recording the phone uploads by itself, sound a phone returned to a lost
recording, a server recording whose newest words are those of a phone upload that joined it, and a recording that
is still open.
"""

from datetime import datetime, timedelta, timezone

from config.conversations_v3 import SPEECH_LANDED_FIELD
from utils.conversations.v3 import policy

QUIET_FIELD = 'v3_quiet_repair'
AFTER = timedelta(days=1)
SERVER_LANE = 'batch_live_v1'
# Go Batch and ``stamp_released_words`` write both in the write that adds the words of released files.
RELEASED_LANDED_FIELD = 'v3_released_words_landed_at'
HELD_ACCEPTED_FIELD = 'v3_held_audio_accepted_at'


def sound_stored_at(source):
    """When the server had all sound behind the newest words of a recording, else None."""
    repair = source.get('record_audio_partial') or {}
    ended = source.get('record_audio_closed') is True or bool(repair)
    returned = ('record_retry_partial', 'record_wal_handoff_present')  # A phone brought this sound itself, later.
    if repair.get('retry_proof_sha256') or any(source.get(field) for field in returned):
        return None
    # Only a recording the server alone was to transcribe carries the end of its stored sound.
    sound_ended = _clock(source.get('server_batch_audio_end')) or _clock(source.get('finished_at'))
    accepted = _released_file_accepted_at(source)
    if accepted:
        return max(accepted, sound_ended) if sound_ended else None
    if source.get('record_lane_owner') != SERVER_LANE or not ended or _upload_landed_last(source):
        return None
    return sound_ended


def _released_file_accepted_at(source):
    """When the server had the newest sound, if a released file brought the newest words, else None."""
    released = _clock(source.get(RELEASED_LANDED_FIELD))
    if not released or released != _clock(source.get(SPEECH_LANDED_FIELD)):
        return None  # No such file, or a phone brought words after it.
    return _clock(source.get(HELD_ACCEPTED_FIELD))


def upload_kept_since(job, binding, now):
    """Go's ``serverHadAudio``: since when the server had the upload behind this work, if the server is what kept it.

    A held file brings its time. Any other upload counts once it waited here for over a day, in the queue or parked
    until its owner has allowance again. Sound of a recording that the server transcribes itself is not an upload.
    """
    job = job or {}
    if job.get('held_accepted_at'):
        return job['held_accepted_at']
    queued = job.get('enqueued_at')
    waited = isinstance(queued, (int, float)) and queued > 0 and now - queued > AFTER.total_seconds()
    return queued if waited and not binding.record_origin and not binding.native_record else None


def stamp_released_words(result, stored, accepted_at):
    """Go's ``stampReleasedWords`` for an upload that Python transcribed: ``result`` has its words and landing time.

    ``stored`` are the rows it joined as they were. Their words are in the card too, so the time is never older than
    those: fresh ones keep the card an ordinary one.
    """
    if not accepted_at:
        return
    earlier = [_released_file_accepted_at(row) or _clock(row.get(SPEECH_LANDED_FIELD)) for row in stored]
    result[RELEASED_LANDED_FIELD] = result[SPEECH_LANDED_FIELD]
    result[HELD_ACCEPTED_FIELD] = max([datetime.fromtimestamp(accepted_at, timezone.utc), *filter(None, earlier)])


def _upload_landed_last(source):
    """Whether a phone upload joined this recording and its words are the newest: no run of the server ended since."""
    landed = _clock(source.get(SPEECH_LANDED_FIELD))
    if not landed or not source.get('sync_recorded_end_at') or policy.transcription_pending(source):
        return False
    applied = _clock((source.get('record_audio_partial') or {}).get('applied_at'))
    return not applied or applied < landed


def _clock(value):
    try:
        return policy.capture_clock(value)
    except (OSError, OverflowError, ValueError):  # Not a time: one bad row must not stop the person's builder.
        return None


def words_landed_at(source):
    """When the words of any other recording were ready: the newest stamp it has, or None when it has none."""
    fields = (SPEECH_LANDED_FIELD, 'v3_pending_since', '_v3_revision')
    landed = next((at for at in (_clock(source.get(k)) for k in fields) if at), None)
    repaired = _clock((source.get('record_audio_partial') or {}).get('applied_at'))
    return max(landed, repaired) if landed and repaired else landed


def announce_new_words(result):
    """Words that join a conversation without a recording take its quiet mark off: the person has not heard of them.

    ``result`` is the row about to be saved with the words. The v3 builder decides for its own rows.
    """
    if result.get(QUIET_FIELD) and not result.get('recording') and not result.get('v3_derived'):
        result[QUIET_FIELD] = False


def mark(row, recordings, now):
    """Mark a card this pass sends to its notes, or shows for the first time, when the server is over a day late."""
    if row.get('backfilled'):
        return  # History never owes a delivery.
    sources = [recordings[rid] for rid in row['v3_recording_ids'] if rid in recordings]
    if any(source.get('go_record_chase') and source.get(QUIET_FIELD) for source in sources):
        row[QUIET_FIELD] = True
        return
    stored = [sound_stored_at(source) for source in sources]
    if not any(stored):
        return
    stamps = [_clock(row.get('finished_at'))]
    stamps += [at or words_landed_at(source) for at, source in zip(stored, sources)]
    ready = [at for at in stamps if at is not None]
    if len(ready) == len(stamps) and now - max(ready) > AFTER:
        row[QUIET_FIELD] = True
