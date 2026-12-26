"""A conversation from sound the server kept itself is saved quietly when its words come over a day late.

The server had that sound when the talk ended, so only the server can be late with its words. Announcing the
card then would send a push, webhooks, apps and tasks for an old talk. It takes the quiet repair mark
(``v3_quiet_repair``) instead: notes and memories are written and nothing goes out.

The day is counted from the last sound the server stored, also when it had to leave out a part it could not
read or found the rest later (``record_audio_partial``). Everything else keeps its own clock: a recording the
phone uploads by itself, sound a phone returned to a lost recording, a server recording whose newest words are
those of a phone upload that joined it, and a recording that is still open.
"""

from datetime import timedelta

from config.conversations_v3 import SPEECH_LANDED_FIELD
from utils.conversations.v3 import policy

QUIET_FIELD = 'v3_quiet_repair'
AFTER = timedelta(days=1)
SERVER_LANE = 'batch_live_v1'


def sound_stored_at(source):
    """When the server had all sound of a recording it kept itself, else None."""
    repair = source.get('record_audio_partial') or {}
    ended = source.get('record_audio_closed') is True or bool(repair)
    returned = ('record_retry_partial', 'record_wal_handoff_present')  # A phone brought this sound itself, later.
    if repair.get('retry_proof_sha256') or any(source.get(field) for field in returned):
        return None
    if source.get('record_lane_owner') != SERVER_LANE or not ended or _upload_landed_last(source):
        return None
    # Only a recording the server alone was to transcribe carries the end of its stored sound.
    return _clock(source.get('server_batch_audio_end')) or _clock(source.get('finished_at'))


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
    stored = [sound_stored_at(source) for source in sources]
    if not any(stored):
        return
    stamps = [_clock(row.get('finished_at'))]
    stamps += [at or words_landed_at(source) for at, source in zip(stored, sources)]
    ready = [at for at in stamps if at is not None]
    if len(ready) == len(stamps) and now - max(ready) > AFTER:
        row[QUIET_FIELD] = True
