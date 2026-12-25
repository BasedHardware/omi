"""Late audio that the phone sends under the first session of a recording, though silence has since split it.

The phone keeps the first session's id for the whole recording. After a split it names the later conversation, so the
two do not match, and audio over an hour old is refused (409) again every day, though it may exist nowhere else.

For an account the switch admits, this finds which of that time finished units already hold, stores the files exactly
as they came, and sends only the missing speech to Go, as a conversation of its own. It never adds to a conversation
that exists. Whenever it cannot tell, the answer stays the refusal, and the phone keeps the audio.

Nothing is transcribed twice. The same upload gets the status of its first receipt, once its files are known to be
stored. The same audio in another bundle finds what Go holds of that time: heard audio counts as there, and audio Go
has not finished refuses the upload. Go's log is the lasting record; the claim on the files only covers two requests
at the same moment.

Only sound counts as there. Neither a unit's own time nor a piece of an ordinary upload shows its holes of up to 30 s,
so units are compared by their sources, and in Go only the pieces that this path sent count: it cuts at every hole.

Finished units expire after 45 days. For older audio, under a switch of its own, what the conversations say decides
(``_compare_words``): time with words is there, and time without them is missing, whatever sound the server still has.
Speech where the server has listened, or where words may hide a hole, is neither: the phone keeps such a file.
The same comparison decides for people on the Python engine, whatever the age (``late_rollover_python.py``).
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import partial
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any

from fastapi.responses import JSONResponse
from prometheus_client import Counter

from config import reliability_experiments
from config.record_audio import record_identity
from config.record_wal_duplicate import MERGE_TARGET_FIELD
from database import legal_holds
from database.batch_engine_pin import EnginePin, read_pin
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key, read_batch_owner_snapshot
from database.late_rollover_reads import deletions_since, units_between
from database.missing_target_placement_reads import row as conversation_row, rows_touching
from database.record_wal_duplicate import AuthorityReads, PointReads
from database.sync_record_wait_cache import (
    claim_late_rollover_account,
    claim_late_rollover_files,
    release_late_rollover_account,
)
from utils.batch_pipeline import go_session, late_rollover_python
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.audio import RATE, AudioUnit, audio_unit
from utils.batch_pipeline.capture_decode import decode_units
from utils.batch_pipeline.intake_support import start_response
from utils.batch_pipeline.missing_target_placement_guard import CREATED_AT_TOMBSTONES_DEPLOYED, corrections_edited
from utils.batch_pipeline.record_gap_fill import wav_pcm
from utils.batch_pipeline.recording_coverage import (
    MAX_AUDIO_SECONDS,
    MIN_GAP_SECONDS,
    Unclear,
    live_sound_spans,
    phone_clock_ahead,
    said_lines,
    said_spans,
    sound_spans,
    staged_seconds,
    touching_units,
    uncovered,
    word_spans,
)
from utils.batch_pipeline.retention import RECEIPT_RETENTION
from utils.capture.batch_coverage import covered_response
from utils.conversations.fragment_visibility import is_automatic_discard
from utils.conversations.v3 import triggers as v3_triggers
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor
from utils.other.storage import (
    archive_upload_originals,
    erase_created_originals,
    erase_deleted_originals,
    late_pieces,
    linked_conversations,
)
from utils.stt.local_vad import offline_pcm_speech_segments
from utils.sync.content_id import compute_sync_content_ids
from utils.sync.files import get_timestamp_from_path
from utils.sync.record_token_lease import handoff_committed

logger = logging.getLogger(__name__)

OWNER = 'batch_live_v1'
Span = tuple[float, float]
# File times are used as they are, so that a repeat compares the same times. A phone further off is refused.
CLOCK_LIMIT_SECONDS = 1.0
# No more than this in one upload, and in each file no more than what is there of it, is stored but not transcribed. Nor
# may speech in holes too short to send add up to more.
LEFTOVER_SECONDS = 10.0
# A shorter pause between lines is part of speaking. Speech that fills most of a longer one may have lost its words.
PAUSE_SECONDS = 1.0
# Go joins sessions of one phone up to this far apart (session.CaptureGap), and stored ends may miss trailing audio.
NEAR_SECONDS = 120.0
MAX_RANGE_SECONDS = 12 * 3600  # the longest recording
MAX_CONVERSATIONS = 16
MAX_READS = 400
MAX_CUTS = 16
MAX_LINKS = 48  # an object's metadata holds 8 KiB
# From the start to the last check before a file is stored or anything is sent. Far below the 180 s that the claim on
# the files lasts, so the same audio in another bundle cannot come in meanwhile, though the request may run for an hour.
WORK_SECONDS = 60.0
# How far from the files a row of joined pieces is followed. One question to Go covers a day and at most 256 pieces.
SESSION_WINDOW_SECONDS = 2 * 3600.0
DAY_SECONDS = 86400.0
# From this age Go marks a v3 recording historical (rules/assign_session.go): no push, webhook, app or task for it.
QUIET_AFTER_SECONDS = 3 * DAY_SECONDS
# Older audio has more deletions after it.
OLD_DELETIONS = 1024
MAX_UNIT_SECONDS = 7200  # the ceiling of BATCH_PIPELINE_UNIT_SECONDS (config/batch_pipeline_providers.py)
# What Go has listened to. Every other state may still get words, or belongs to a conversation not asked about.
HEARD = frozenset({'text', 'silence', 'no_words', 'speech_no_text'})
# An Android id is shared by all phones with the same firmware (sessionstore/recorded.go oneIPhone).
ONE_IPHONE = re.compile('ios_(?!e3b0c442)[0-9a-f]{8}')
RESTRICTED = (
    'discarded',
    'is_locked',
    'sync_merged_from',
    'smart_merge',
    MERGE_TARGET_FIELD,
    'record_audio_removal_pending',
    'v3_audio_erased',
    'v3_audio_purge_pending',
)
# In older audio's conversations these are no obstacle: the words of what our system merged in are there to compare,
# and what it discarded on its own keeps them. The person's own merges, discards and edits are refused separately.
OURS = ('discarded', 'sync_merged_from', 'smart_merge')

OUTCOMES = (
    # Accepted: nothing was missing, only silence was, only a few seconds were, speech was sent, or it was before.
    'covered',
    'silent',
    'leftover',
    'sent',
    'repeated',
    # The same for audio older than its units.
    'old_covered',
    'old_silent',
    'old_leftover',
    'old_sent',
    # The same for people on the Python engine, whatever the age.
    'python_covered',
    'python_silent',
    'python_leftover',
    'python_sent',
    'python_repeated',
    # Refused as before.
    'account_busy',
    'admission_refused',
    'audio',
    'before_markers',
    'busy',
    'changed',
    'clock',
    'deleted',
    'edited',
    'failed',
    'go_failed',
    'go_held',
    'go_recording',
    'go_unavailable',
    'go_unclear',
    'go_unfinished',
    'has_words',
    'inside_recording',
    'live_sound',
    'long_line',
    'many_conversations',
    'many_deletions',
    'no_units',
    'no_words',
    'not_stored',
    'not_this_recording',
    'not_v3',
    'other_conversation',
    'process_busy',
    'python_failed',
    'python_limit',
    'python_no_minutes',
    'restricted',
    'slow',
    'too_large',
    'unfinished',
    'unit_holes',
    'unplaced',
    'wait_for_quiet',
)
uploads = Counter(
    'omi_record_wal_handoff_late_rollover_uploads_total',
    'Late uploads under the first session of a split recording, of accounts the switch admits, by outcome',
    ['outcome'],
)
seconds = Counter(
    'omi_record_wal_handoff_late_rollover_seconds_total',
    'Audio seconds of late uploads by what became of them: refused covers everything the phone keeps',
    ['kind'],
)
for _outcome in OUTCOMES:
    uploads.labels(_outcome)
# Speech the phone keeps, because sending it could double words or grow a finished recording. The last two are speech
# in time that only a line much longer than its words accounts for, or only a pause or a finished unit without words.
# ``edge`` is speech beside a line that was accepted without words of its own (_missing_speech). ``unfilled`` is a part of
# ``covered``: speech in lines and short pauses that is more than the words there take.
KEPT_SPEECH = ('has_words', 'inside_recording', 'live_sound', 'long_line', 'no_words')
for _kind in ('covered', 'sent', 'python_sent', 'silent', 'leftover', 'edge', 'unfilled', *KEPT_SPEECH, 'refused'):
    seconds.labels(_kind)
# So that phones with hundreds of old files cannot fill the threads that every upload shares.
_slots = threading.BoundedSemaphore(2)


class Refused(Exception):
    """This upload keeps the refusal it gets today. ``args``: the outcome to count, and the speech it is about."""


@dataclass(frozen=True)
class Upload:
    store: Any
    uid: str
    sid: str
    cid: str
    source: str
    device: str
    pin: EnginePin
    paths: tuple[str, ...] = ()
    deadline: float = float('inf')
    known: dict = field(default_factory=dict, compare=False, repr=False)  # the sound of units read before
    taken: bool = False  # an engine has this upload already; if it is Go, only its originals are missing
    expired: bool = False  # recorded so long ago that finished units may be gone

    @property
    def python(self) -> bool:
        return self.pin.engine == 'python'

    @property
    def by_words(self) -> bool:
        return self.expired or self.python


@dataclass(frozen=True)
class Found:
    """What is known of the files' time. Compared again right before anything is sent."""

    generation: int
    covered: tuple[Span, ...]
    unproven: tuple[Span, ...]  # another conversation was recorded then, and nothing shows if it is this audio
    recordings: tuple[tuple[float, float, bool], ...]  # Go adds a chunk to these; True: only when inside them
    # Conversations that hold audio of this time, or may be given it: deleting any of them must erase the files.
    neighbours: tuple[str, ...] = field(compare=False)
    live: dict[str, dict] = field(default_factory=dict, compare=False, repr=False)  # rows recorded live near the files
    ordinary: tuple[Span, ...] = ()  # Go's conversations here that are not v3, so nothing keeps them quiet
    bound: bool = False  # a session that Go may put speech of this time into may belong to a live recording
    holding: tuple[str, ...] = field(default=(), compare=False)  # the neighbours that already hold audio of this time
    dead: frozenset[str] = field(default=frozenset(), compare=False)  # the conversations deleted since the files' time
    lines: tuple[tuple[float, float, float], ...] = ()  # compared by words only: the lines that prove ``covered``


@dataclass(frozen=True)
class Doubt:
    """Seconds of speech in covered time that may have no words (``_doubtful_speech``)."""

    total: float  # may be a hole
    files: tuple[float, ...]  # the same for each file, at most
    edges: tuple[float, ...]  # beside a line, for each file
    unfilled: float  # what the words of the lines do not fill, though every line by itself is an ordinary one


def enabled(uid: str) -> bool:
    """Off the event loop only: there the first check of an account may miss its rule."""
    return reliability_experiments.enabled(reliability_experiments.LATE_ROLLOVER_UPLOAD_FLAG_KEY, uid)


def old_enabled(uid: str) -> bool:
    return reliability_experiments.enabled(reliability_experiments.LATE_ROLLOVER_OLD_FILES_FLAG_KEY, uid)


def _at(value: float) -> datetime:
    return datetime.fromtimestamp(value, timezone.utc)


def _time(value: Any, default: float) -> float:
    return value.timestamp() if isinstance(value, datetime) else default


def _touches(span: Span, files: list[Span], margin: float = -MIN_GAP_SECONDS) -> bool:
    """Whether they share time. File names have whole seconds, so a shared second or two is only a boundary."""
    return any(span[0] - margin <= end and span[1] + margin >= start for start, end in files)


def _row_span(row: dict) -> Span:
    return _time(row.get('started_at'), 0.0), _time(row.get('finished_at'), float('inf'))


def _put_away(card: dict) -> bool:
    """Whether the person discarded this v3 card or merged it by hand. Its recordings do not say so."""
    # Only the person's own discard writes False (conversations.set_conversation_as_discarded), and taking it back True.
    discarded = card.get('sync_relevance_user_kept') is False
    return discarded or bool((card.get('external_data') or {}).get('merge_metadata'))


def _belongs(row: dict, low: float, high: float) -> bool:
    """Whether the files lie within the longest recording of this one. Not if it has no start or end.

    With another clock while it was recorded, a deletion near the files' time would say nothing about them.
    """
    start, end = (_time(row.get(field), math.nan) for field in ('started_at', 'finished_at'))
    return start - MAX_RANGE_SECONDS <= low and high <= end + MAX_RANGE_SECONDS


def _may_hold(marker: dict, files: list[Span]) -> bool:
    """Whether a deleted conversation may have held this audio. Its marker has no end, only a longest length."""
    # Older markers have only the creation, at most half an hour after the start (session_recovery.go).
    start = _time(marker.get('started_at'), _time(marker.get('created_at'), 0.0) - 3600)
    if marker.get('has_merged_sources') or start <= 0:
        return True
    return any(start <= end + NEAR_SECONDS and start >= begin - MAX_RANGE_SECONDS for begin, end in files)


def _in_time(upload: Upload) -> None:
    if time.monotonic() >= upload.deadline:
        raise Refused('slow')


def _same_phone(row: dict, upload: Upload) -> bool:
    return row.get('source') == upload.source and row.get('client_device_id') == upload.device


def _closed_live(row: dict) -> bool:
    return row.get('record_lane_owner') == OWNER and bool(row.get('record_audio_closed'))


def compare(upload: Upload, files: list[Span]) -> Found:
    """Read once what every conversation, deletion and Go piece says about the files' time. Metadata only."""
    low, high = min(start for start, _ in files), max(end for _, end in files)
    if high - low > MAX_RANGE_SECONDS:
        raise Refused('too_large')
    _in_time(upload)
    if upload.by_words:
        return _compare_words(upload, files, low, high)
    client, uid = upload.store.client, upload.uid
    # Python may have taken some of it, as this repair, before the account moved to Go. It still makes words of it.
    since = low - late_rollover_python.UNIT_SECONDS
    units = units_between(client, upload.store.namespace, privacy_owner_key(uid), since, high)
    if units is None:
        raise Refused('many_conversations')
    if any((u.get('projection_binding') or {}).get('own_run') and _touches(_unit_span(u), files) for u in units):
        raise Refused('other_conversation')
    rows = rows_touching(client, uid, _at(low - NEAR_SECONDS), _at(high + NEAR_SECONDS))
    markers = deletions_since(client, uid, _at(low))
    if rows is None or markers is None:
        raise Refused('many_conversations')
    if any(row.get('deleted') for row in rows) or any(_may_hold(marker, files) for marker in markers):
        raise Refused('deleted')
    if any(row.get('v3_derived') and _put_away(row) and _touches(_row_span(row), files) for row in rows):
        raise Refused('restricted')
    # Apart from that, a v3 card only shows recordings, and they are in the list themselves.
    ids = {upload.cid, *(row['id'] for row in rows if not row.get('v3_derived'))}
    if len(ids) > MAX_CONVERSATIONS:
        raise Refused('many_conversations')

    def read(tx):
        tx.read_budget = PointReads(tx.read_budget, limit=MAX_READS)
        if read_pin(tx.get('owners', privacy_owner_key(uid))) != upload.pin:
            raise Refused('changed')
        snapshots: dict = {}
        generation = read_batch_owner_snapshot(
            tx.client,
            tx.transaction,
            uid,
            conversation_ids=ids,
            expected_generation=None,
            snapshots=snapshots,
            read_budget=AuthorityReads(tx.read_budget, limit=MAX_READS),
        )
        units, unproven, recordings, neighbours, ordinary, live = {}, [], [], [], [], {}
        for key in sorted(ids):
            row, span = snapshots['conversations'][key], _row_span(snapshots['conversations'][key])
            same_phone = _same_phone(row, upload)
            same_recording = (row.get('external_data') or {}).get('recording_origin_id') == upload.sid and same_phone
            if key == upload.cid and not (
                same_recording
                and _closed_live(row)
                and row.get('private_cloud_sync_enabled') is True
                and _belongs(row, low, high)
            ):
                raise Refused('not_this_recording')
            if row.get('deleted') or row.get('sync_merged_into') or row.get('deleted_spans'):
                raise Refused('deleted')
            touches = _touches(span, files)
            merged = (row.get('external_data') or {}).get('merge_metadata')
            if (merged or any(row.get(field) for field in RESTRICTED)) and (touches or key == upload.cid):
                raise Refused('restricted')
            made_by_go = row.get('sync_batch_session_id') == key
            if made_by_go and same_phone:
                neighbours.append(key)  # its audio is what Go lists below
                if row.get('recording') is not True:
                    ordinary.append(span)
                continue
            if row.get('recording') and row.get('client_device_id') == upload.device:
                recordings.append((*span, _closed_live(row)))
            if same_recording or ONE_IPHONE.fullmatch(upload.device) and same_phone and touches:
                if row.get('record_lane_owner') == OWNER and not row.get('record_audio_closed') and touches:
                    raise Refused('unfinished')
                held = None
                if row.get('record_lane_owner') == OWNER:
                    live[key] = row
                    if touches and tx.get('content', f'{uid}/{record_identity(uid, key)[0]}').get('engine') == 'go':
                        raise Refused('go_held')  # Go does not say which audio of a recording it holds has failed
                    held = touching_units(tx, uid, key, low, high)
                units[key] = [
                    unit
                    for unit in held or ()
                    if _touches((unit['capture_at'], unit['capture_at'] + unit['duration_seconds']), files, 0.0)
                ]
                if held is None and touches:
                    if same_recording:
                        raise Refused('no_units')
                    unproven.append(span)
            elif touches:
                unproven.append(span)
        found = Found(
            generation, (), tuple(unproven), tuple(recordings), tuple(neighbours), live, ordinary=tuple(ordinary)
        )
        return found, units

    found, units = upload.store.run_read_only(read)
    found = replace(found, dead=frozenset(marker['id'] for marker in markers))
    covered = sound_spans(upload.store, sum(units.values(), []), upload.deadline, upload.known)
    made_by_go = {row['id']: _row_span(row) for row in rows if row['id'] in found.neighbours}
    holding = {key for key, row in found.live.items() if units.get(key) or _touches(_row_span(row), files, 0.0)}
    here, linked = _go_side(upload, files, low, high, found, made_by_go, holding)
    if here and not upload.taken and not late_pieces(uid, list(upload.paths)).issuperset(here):
        raise Refused('go_unclear')
    return replace(found, covered=(*sorted(covered), *sorted(here.values())), **linked)


def _go_side(
    upload: Upload,
    files: list[Span],
    low: float,
    high: float,
    found: Found,
    made_by_go: dict[str, Span],
    holding: set[str],
) -> tuple[dict[str, Span], dict[str, Any]]:
    """What Go has heard of the files' time by key, and ``neighbours``, ``holding`` and ``bound`` of ``Found``."""
    heard, waiting = _go_pieces(upload, (upload.cid, *found.neighbours), low - NEAR_SECONDS, high + NEAR_SECONDS)
    here = {key: span for key, span in heard.items() if _touches(span, files)}
    if not upload.taken and any(_touches(span, files) for span in waiting.values()):
        raise Refused('go_unfinished')
    rows = list(made_by_go.values())
    sessions, bound = _sessions(upload, low, high, rows, found.recordings) if heard or waiting else (set(), False)
    joined = {*found.neighbours, *sessions}
    near = {*holding, *joined, *map(go_session.successor_id, joined)}
    holding = holding | {key for key, span in made_by_go.items() if _touches(span, files, 0.0)}
    # Even a second of it, and before Go has listened: deleting that conversation later must erase the files too.
    close = {key for key, span in {**heard, **waiting}.items() if _touches(span, files, 0.0)}
    if close:  # in a conversation of Go's at this time, in the next session after it, or in one without a row yet
        hidden = sessions if any(f'bss_{key}' in sessions for key in close) else set()
        holding |= {*hidden, *map(go_session.successor_id, {*hidden, *(holding & joined)})}
    # Nothing can join a deleted conversation any more, and a file linked to one goes with the next clean-up.
    near, holding = near - found.dead, holding - found.dead
    return here, dict(neighbours=tuple(sorted(near)), holding=tuple(sorted(holding)), bound=bound)


def _deleted_then(client, uid: str, markers: list[dict], files: list[Span]) -> bool:
    """Whether the person may have deleted this audio. A marker without a time is judged by its conversation, if left."""
    timeless = [m for m in markers if not isinstance(m.get('started_at') or m.get('created_at'), datetime)]
    if any(_may_hold(marker, files) for marker in markers if marker not in timeless):
        return True
    if len(timeless) > MAX_CONVERSATIONS:
        raise Refused('many_deletions')
    return any(
        _may_hold(dict(marker, started_at=(conversation_row(client, uid, marker['id']) or {}).get('started_at')), files)
        for marker in timeless
    )


def _compare_words(upload: Upload, files: list[Span], low: float, high: float) -> Found:
    """``compare`` for audio older than its units: what each conversation says stands in for them.

    A stretch with words is there. A stretch without them is missing even where live sound is stored: no unit is left
    that could still make words of that sound, so the speech detector decides about it as about any other.

    People on Python are compared like this at any age, so that nothing depends on units that no longer say which of
    their time was silence between two files. While a unit may still come, ``_check_doubles`` looks at the sound too.
    """
    if low < CREATED_AT_TOMBSTONES_DEPLOYED.timestamp():
        raise Refused('before_markers')  # a deletion then may have left a marker that says nothing about its time
    client, uid = upload.store.client, upload.uid
    rows = rows_touching(client, uid, _at(low - NEAR_SECONDS), _at(high + NEAR_SECONDS))
    units = units_between(client, upload.store.namespace, privacy_owner_key(uid), low - MAX_UNIT_SECONDS, high)
    if rows is None or units is None:
        raise Refused('many_conversations')
    # What our system merged away is deleted too, and is compared through the conversation it went into.
    if any(row.get('deleted') and not row.get('sync_merged_into') for row in rows):
        raise Refused('deleted')
    markers = deletions_since(client, uid, _at(low), OLD_DELETIONS)
    if markers is None:
        raise Refused('many_deletions')
    if _deleted_then(client, uid, markers, files):
        raise Refused('deleted')
    if any(row.get('v3_derived') and _put_away(row) and _touches(_row_span(row), files) for row in rows):
        raise Refused('restricted')
    # Apart from that, a v3 card only shows recordings, and they are in the list themselves.
    ids = {upload.cid, *(row['id'] for row in rows if not row.get('v3_derived'))}
    if len(ids) > MAX_CONVERSATIONS:
        raise Refused('many_conversations')

    def read(tx):
        tx.read_budget = PointReads(tx.read_budget, limit=MAX_READS)
        if read_pin(tx.get('owners', privacy_owner_key(uid))) != upload.pin:
            raise Refused('changed')
        snapshots: dict = {}
        # Follows every merge to the conversation that is left, and raises when the person deleted that one.
        generation = read_batch_owner_snapshot(
            tx.client,
            tx.transaction,
            uid,
            conversation_ids=ids,
            expected_generation=None,
            snapshots=snapshots,
            read_budget=AuthorityReads(tx.read_budget, limit=MAX_READS),
        )
        found = snapshots['conversations']
        waiting = [
            key
            for key, row in found.items()
            if row.get('record_lane_owner') == OWNER
            and (
                (job := tx.get('jobs', record_identity(uid, key)[1])).get('state') == 'record_pending'
                or job.get('recovery_state')
            )
        ]
        return generation, found, waiting

    generation, found, waiting = upload.store.run_read_only(read)
    lines, covered, unproven, recordings, neighbours, ordinary, holders, live = [], [], [], [], [], [], set(), {}
    survivors = {row['sync_merged_into'] for row in found.values() if row.get('deleted')}
    one_iphone = bool(ONE_IPHONE.fullmatch(upload.device))
    for key in sorted(found):
        row, span = found[key], _row_span(found[key])
        same_phone = _same_phone(row, upload)
        same_recording = (row.get('external_data') or {}).get('recording_origin_id') == upload.sid and same_phone
        if key == upload.cid and not (
            same_recording
            and row.get('record_lane_owner') == OWNER
            and row.get('private_cloud_sync_enabled') is True
            and _belongs(row, low, high)
        ):
            raise Refused('not_this_recording')
        made_by_go = row.get('sync_batch_session_id') == key and same_phone
        if made_by_go:
            neighbours.append(key)
        touches = _touches(span, files)
        if row.get('deleted_spans') or row.get('sync_merged_into') and not row.get('deleted'):
            raise Refused('deleted')
        if key in waiting and (touches or key == upload.cid):
            raise Refused('unfinished')
        if row.get('deleted'):
            if found[row['sync_merged_into']].get('v3_derived') and not row.get('v3_rederive_live_run'):
                raise Refused('restricted')  # only a retired card goes into a card
            continue
        if row.get('v3_derived'):
            continue  # it shows recordings, which are in the list themselves
        if made_by_go:
            if row.get('recording') is not True:
                ordinary.append(span)
        elif row.get('recording') and row.get('client_device_id') == upload.device:
            recordings.append((*span, _closed_live(row)))
        same_audio = same_recording or one_iphone and same_phone
        if key in survivors or same_audio and _touches(span, files, 0.0):
            holders.add(key)
        if not (touches or key == upload.cid or key in survivors):
            continue
        if (
            any(row.get(name) for name in RESTRICTED if name not in OURS)
            or (row.get('external_data') or {}).get('merge_metadata')
            or row.get('discarded')
            and not is_automatic_discard(row)
        ):
            raise Refused('restricted')
        if (
            row.get('has_transcript_corrections')
            or row.get('transcript_correction_overlay')
            or corrections_edited(row, uid)
        ):
            raise Refused('edited')
        if row.get('record_lane_owner') == OWNER:
            # Never closed: more words may come, for older audio only while it still grows long after the files.
            if not _closed_live(row) and (not upload.expired or span[1] > high + MAX_RANGE_SECONDS):
                raise Refused('unfinished')
            live[key] = row
        said = said_lines(uid, row)
        if same_audio:
            lines.extend(said)
            covered.extend(said_spans(said))
        else:
            unproven.extend(said_spans(said))
    known = Found(
        generation,
        (),
        tuple(unproven),
        tuple(recordings),
        tuple(neighbours),
        live=live,
        ordinary=tuple(ordinary),
        dead=frozenset(marker['id'] for marker in markers),
        lines=tuple(lines),
    )
    here, linked = {}, dict(neighbours=tuple(sorted(holders)), holding=tuple(sorted(holders)), bound=False)
    if upload.pin.epoch or neighbours:  # an account that was never on Go has nothing there
        spans = {key: _row_span(found[key]) for key in neighbours}
        here, linked = _go_side(upload, files, low, high, known, spans, holders)
    held, elsewhere = _unit_times(upload, units, files)
    heard = (*sorted(here.values()), *held)
    if one_iphone:
        covered.extend(heard)
    else:
        elsewhere = (*elsewhere, *heard)
    return replace(known, covered=tuple(covered), unproven=(*known.unproven, *elsewhere), **linked)


def _unit_times(upload: Upload, units: list[dict], files: list[Span]) -> tuple[tuple[Span, ...], tuple[Span, ...]]:
    """When units that still exist were heard, of this phone's audio and of any other's."""
    here, elsewhere = [], []
    for unit in units:
        span = _unit_span(unit)
        if _touches(span, files):
            if unit.get('state') != 'committed' or unit.get('recovery_state'):
                raise Refused('unfinished')  # its words may still come, or are held back from the conversation
            (here if _same_phone(unit.get('projection_binding') or {}, upload) else elsewhere).append(span)
    return tuple(here), tuple(elsewhere)


def _unit_span(unit: dict) -> Span:
    return unit['capture_at'], unit['capture_at'] + (unit.get('duration_seconds') or MAX_UNIT_SECONDS)


def _pieces(upload: Upload, cid: str, low: float, high: float) -> list[dict]:
    _in_time(upload)
    pieces = go_session.pieces(upload.uid, cid, upload.source, upload.device, low, high)
    if pieces is None:
        raise Refused('go_unavailable')
    return pieces


def _go_pieces(upload: Upload, conversations, low: float, high: float) -> tuple[dict[str, Span], dict[str, Span]]:
    """What Go has heard of this phone's time, and what it holds without having heard it, by key."""
    spans, heard = {}, set()
    for cid in conversations:
        for piece in _pieces(upload, cid, low, high):
            spans[piece['key']] = (float(piece['start']), float(piece['end']))
            if piece['state'] in HEARD:
                heard.add(piece['key'])
    return (
        {key: span for key, span in spans.items() if key in heard},
        {key: span for key, span in spans.items() if key not in heard},
    )


def _sessions(upload: Upload, low: float, high: float, rows: list[Span], recordings) -> tuple[set[str], bool]:
    """The conversations without a row yet that Go may put speech of this time into, and ``Found.bound``.

    A session has the name of the first piece it got: any one of a row of pieces, each up to NEAR_SECONDS from the next.
    """
    first, last = low - SESSION_WINDOW_SECONDS, high + SESSION_WINDOW_SECONDS
    spans = {p['key']: (float(p['start']), float(p['end'])) for p in _pieces(upload, upload.cid, first, last)}
    near: set[str] = set()
    while True:
        joined = {key for key, span in spans.items() if _touches(span, [(low, high)], NEAR_SECONDS)}
        if joined == near:
            break
        near = joined
        low, high = min(low, *(spans[key][0] for key in near)), max(high, *(spans[key][1] for key in near))
    # A piece inside a conversation of Go's is in that one, or in the next session after it.
    unnamed = {key for key in near if not any(a <= spans[key][0] and spans[key][1] <= b for a, b in rows)}
    if any(spans[key][0] - NEAR_SECONDS <= first or spans[key][1] + NEAR_SECONDS >= last for key in unnamed):
        raise Refused('go_unfinished')  # the row of pieces may go on, and with it the name
    bound = any(_touches(spans[key], [(a, b) for a, b, _ in recordings], 0.0) for key in near)
    return {f'bss_{key}' for key in unnamed}, bound


def _unbroken(paths: list[str], lengths: dict[str, float]) -> list[list[str]]:
    """The files in groups without a hole between them. The decoder would fill a hole of up to 30 s with zeros."""
    groups, end = [], float('-inf')
    for path in sorted(paths, key=lambda path: (get_timestamp_from_path(path), path)):
        start = get_timestamp_from_path(path)
        if start - end >= MIN_GAP_SECONDS:
            groups.append([])
        groups[-1].append(path)
        end = max(end, start + lengths[path])
    return groups


def _decode(paths: list[str]) -> tuple[list[tuple[float, bytes]], list[Span]]:
    """The upload as the ordinary path decodes it, but cut at each hole, and the time of each file.

    The files stay: the refusal may need them.
    """
    with tempfile.TemporaryDirectory(dir=Path(paths[0]).parent) as directory:
        links = {str(Path(directory) / Path(path).name): staged_seconds(path) for path in paths}
        if sum(links.values()) > MAX_AUDIO_SECONDS:
            raise Refused('too_large')
        for path, link in zip(paths, links):
            os.link(path, link)
        audio = [
            (unit.capture_at, wav_pcm(unit.wav))
            for group in _unbroken(list(links), links)
            for unit in decode_units(group)
        ]
    if not audio:
        raise Refused('audio')
    starts = [(get_timestamp_from_path(link), length) for link, length in links.items()]
    return audio, [(float(start), start + length) for start, length in starts]


def _parts(at: float, pcm: bytes) -> list[tuple[float, bytes]]:
    size = late_rollover_python.UNIT_SECONDS * RATE * 2
    return [(at + start / 2 / RATE, pcm[start : start + size]) for start in range(0, len(pcm), size)]


def _span(at: float, pcm: bytes) -> Span:
    return at, at + len(pcm) / 2 / RATE


def _total(spans) -> float:
    return sum(end - start for start, end in spans)


def _overlap(spans, within: Span) -> list[Span]:
    clipped = ((max(start, within[0]), min(end, within[1])) for start, end in spans)
    return [(start, end) for start, end in clipped if start < end]


def _cut(at: float, pcm: bytes, start: float, end: float) -> bytes:
    first, last = (max(0, round((moment - at) * RATE)) * 2 for moment in (start, end))
    return pcm[first:last]


def _missing_speech(
    audio, files: list[Span], found: Found, doubt: Doubt
) -> tuple[list[tuple[float, bytes]], dict[str, float], str]:
    """The missing stretches with speech, cut at their own time, the seconds of each kind, and the outcome."""
    holes, short = [], []
    for at, pcm in audio:
        for start, end in uncovered(*_span(at, pcm), found.covered, minimum=0.0):
            (holes if end - start >= MIN_GAP_SECONDS else short).append((start, _cut(at, pcm, start, end)))
    long, rest = (_total(_span(at, pcm) for at, pcm in pieces) for pieces in (holes, short))
    edge = sum(doubt.edges)
    there = _total(_span(at, pcm) for at, pcm in audio) - long - rest - doubt.total - edge
    # File by file, though several in a row make one stretch: a file that is there says nothing about the next one.
    gone = [_total(uncovered(*file, found.covered, minimum=0.0)) for file in files]

    def few(total: float, each: list[float], sent: list[float]) -> bool:
        """Whether so much of the holes, and all of ``doubt``, may get no words: in each file no more than what is there.

        Only speech beside a line may be more, in a file that something is sent from: up to what is there and is sent.
        """
        if total + doubt.total + edge > LEFTOVER_SECONDS:
            return False
        for file, missing, lost, unsure, beside, heard in zip(files, gone, each, doubt.files, doubt.edges, sent):
            stays = _total([file]) - missing - unsure - beside
            if lost + unsure > stays or lost + unsure + beside > stays + heard:
                return False
        return True

    nothing = [0.0] * len(files)
    if few(long + rest, gone, nothing):
        kinds = dict(covered=there, leftover=long + rest + doubt.total, edge=edge, unfilled=doubt.unfilled)
        return [], kinds, 'leftover' if holes or doubt.total or edge else 'covered'
    cuts = [(at, pcm) for at, pcm in holes if offline_pcm_speech_segments(pcm)]
    heard = [_total(_overlap([_span(at, pcm) for at, pcm in cuts], file)) for file in files]
    if not few(0.0, nothing, heard):
        raise Refused('no_words', doubt.total + edge)
    # Speech in the short holes gets no words, whatever is sent, and after any of these answers the phone may delete it.
    pieces = [b''.join(_cut(at, pcm, *file) for at, pcm in short) for file in files]
    if not few(rest, [len(pcm) / 2 / RATE for pcm in pieces], heard):
        speech = [
            _total((part['start'], part['end']) for part in offline_pcm_speech_segments(pcm)) if pcm else 0.0
            for pcm in pieces
        ]
        if not few(sum(speech), speech, heard):
            raise Refused('unit_holes')
    if len(cuts) > MAX_CUTS:
        raise Refused('too_large')
    sent = _total(_span(at, pcm) for at, pcm in cuts)
    kinds = dict(covered=there, sent=sent, silent=long - sent, leftover=rest + doubt.total, edge=edge)
    kinds['unfilled'] = doubt.unfilled
    return cuts, kinds, 'sent' if cuts else 'silent' if holes else 'leftover'


def _links(found: Found, keys: list[str], wide: bool, made: list[str]) -> list[str]:
    """The conversations whose deletion must erase the files.

    If speech goes to Go, it may join any session near it, or start its own under the name of its first piece. If none
    does, a conversation that only stands near has none of this sound, and deleting it must leave the files. ``made``: what
    Python will call the new conversation.
    """
    own = [f'bss_{key}' for key in keys]
    links = {*found.neighbours, *own, *map(go_session.successor_id, own)} if wide else {*found.holding, *made}
    if len(links) > MAX_LINKS:
        raise Refused('many_conversations')
    return sorted(links)


def _doubtful_speech(audio, files: list[Span], found: Found) -> Doubt:
    """Speech in covered time that no words vouch for, and apart from it what is beside a line.

    That is speech within two seconds of one. It may belong to the line, so it is never sent. Where it fills no more
    than half of the time there, it is taken for the line's own end or beginning.

    A pause between lines may be a hole. So may a part of a finished unit: it also spans the silence that the decoder
    puts between two files, up to 30 s. And a line may hide one: at most the speech here that its words do not fill.
    A line may end a little early, or be slow, but all of that together must not come to more than a few seconds.

    Nor may the words of all lines leave more than a third of the speech there unfilled, short lines and short pauses
    included. That is two words a second, as for one line.
    """
    total = hidden = claimed = filled = 0.0
    doubts, edges = [0.0] * len(files), [0.0] * len(files)
    said = [(start, end) for start, end, _ in found.lines]
    near = [(start - MIN_GAP_SECONDS, end + MIN_GAP_SECONDS) for start, end in said]
    for at, pcm in audio:
        begin, stop = _span(at, pcm)
        speech = [(at + part['start'], at + part['end']) for part in offline_pcm_speech_segments(pcm)]

        def spoken(spans) -> float:
            return sum(max(0.0, min(end, right) - max(start, left)) for start, end in spans for left, right in speech)

        def share(each: list[float], spans, most: float = math.inf) -> None:
            for index, file in enumerate(files):
                each[index] += min(most, spoken(_overlap(spans, file)))

        missing = uncovered(begin, stop, found.covered, minimum=0.0)
        claimed += spoken([(begin, stop)]) - spoken(missing)
        for pause in uncovered(begin, stop, [*said, *missing], minimum=PAUSE_SECONDS):
            far = uncovered(*pause, near)
            total += spoken(far)
            claimed -= spoken(far)
            share(doubts, far)
            for start, end in uncovered(*pause, far, minimum=PAUSE_SECONDS):
                heard = spoken([(start, end)])
                if heard > (end - start) / 2:
                    claimed -= heard
                    share(edges, [(start, end)])
        for index, (first, last, unsaid) in enumerate(found.lines):
            start, end = max(first, begin), min(last, stop)
            if end <= start:
                continue
            heard = spoken([(start, end)])
            filled += min(heard, (last - first - unsaid) * (end - start) / (last - first))
            if end - start < MIN_GAP_SECONDS:
                continue
            unfilled = heard - max(0.0, end - start - unsaid)
            if unfilled <= heard / 3 and unfilled < LEFTOVER_SECONDS:  # not even two words a second
                continue
            others = [near[i] for i, line in enumerate(found.lines) if i != index and line[2] < LEFTOVER_SECONDS]
            rest = uncovered(start, end, others)
            open_ = min(unfilled, spoken(rest))
            if unfilled >= LEFTOVER_SECONDS:
                hidden += open_
            else:
                total += open_
                claimed -= open_
                share(doubts, rest, open_)
    unfilled = max(0.0, claimed - filled)
    if hidden or unfilled > max(LEFTOVER_SECONDS, claimed / 3):
        raise Refused('long_line', hidden or unfilled)
    return Doubt(total, tuple(doubts), tuple(edges), unfilled)


def _is_old(cuts: list[Span], arrived_at: float) -> bool:
    return arrived_at - min(start for start, _ in cuts) > DAY_SECONDS


def _check_target(upload: Upload, cuts: list[Span], found: Found, arrived_at: float) -> None:
    """Refuse speech that would double, join a conversation that exists, or announce an old one as new."""
    if any(_touches(span, cuts) for span in found.unproven):
        raise Refused('other_conversation')
    if upload.python:  # nothing there adds it to a recording, and any old conversation is quiet
        old = [start for start, _ in cuts if arrived_at - start > DAY_SECONDS]
        if any(not late_rollover_python.quiet(start, arrived_at) for start in old):
            raise Refused('wait_for_quiet')
        return
    for start, end in cuts:
        for left, right, closed in found.recordings:
            if left <= end and right >= start and not (closed and (start < left or end > right)):
                raise Refused('inside_recording')
    if found.bound:
        raise Refused('go_recording')
    if not _is_old(cuts, arrived_at):
        return
    if arrived_at - max(end for _, end in cuts) <= QUIET_AFTER_SECONDS:
        raise Refused('wait_for_quiet')
    # Speech joins a conversation of Go's this near, and only a v3 one is then marked historical.
    if any(_touches(span, cuts, NEAR_SECONDS) for span in found.ordinary):
        raise Refused('not_v3')
    if not v3_triggers.admits_new(upload.uid, {'source': upload.source}):
        raise Refused('not_v3')


def _check_doubles(upload: Upload, cuts: list[Span], found: Found) -> None:
    """Refuse speech that a live recording may already have, though no finished unit holds it.

    For older audio the words are compared already, and stored sound without words is no reason to refuse.
    """
    if upload.expired:
        return
    if any(_touches(span, cuts) for row in found.live.values() for span in word_spans(upload.uid, row)):
        raise Refused('has_words')
    for key in found.live:
        _in_time(upload)
        if any(_touches(span, cuts) for span in live_sound_spans(upload.uid, key)):
            raise Refused('live_sound')


def _compare_again(upload: Upload, files: list[Span], found: Found, created: list, wide: bool) -> Found:
    """The files are stored now. Everything must still hold, and they must be linked to every conversation there is."""
    now = compare(upload, files)
    before, after = (each.neighbours if wide else each.holding for each in (found, now))
    allowed = (
        enabled(upload.uid)
        and (not upload.expired or old_enabled(upload.uid))
        and (not upload.python or late_rollover_python.enabled(upload.uid))
    )
    if not allowed or now != found or not set(after) <= set(before):
        raise Refused('changed')
    # A deletion that ended before the files were linked has missed them, and an earlier try may have linked them.
    links = linked_conversations(upload.uid, list(upload.paths))
    if links is None:
        raise Refused('not_stored')
    if links & now.dead:
        raise Refused('deleted')
    # From here on a deletion finds the files by their links, and Go may take the speech though its answer is lost.
    created.clear()
    return now


def _still_stored(upload: Upload) -> bool:
    """Whether every original of an upload that was taken before is stored, and none of its conversations was deleted."""
    links = linked_conversations(upload.uid, list(upload.paths))
    if links is None:
        return False
    since = min(get_timestamp_from_path(path) for path in upload.paths)
    markers = deletions_since(upload.store.client, upload.uid, _at(since), OLD_DELETIONS)
    if markers is None:
        raise Refused('many_conversations')
    if any(marker['id'] in links for marker in markers):
        raise Refused('deleted')
    return True


def _erase_if_deleted(upload: Upload, files: list[Span], created: list[tuple[str, int]]) -> None:
    """A deletion that began before the files were stored and linked may have missed them. The phone still has them."""
    client, uid, since = upload.store.client, upload.uid, _at(min(start for start, _ in files))
    try:  # by the same rule as the comparison
        if upload.by_words:
            markers = deletions_since(client, uid, since, OLD_DELETIONS)
            deleted = markers is None or _deleted_then(client, uid, markers, files)
        else:
            markers = deletions_since(client, uid, since)
            deleted = markers is None or any(_may_hold(marker, files) for marker in markers)
    except Refused:
        deleted = True
    if not deleted:
        return
    try:
        legal_holds.assert_account_deletion_permitted(uid)
    except legal_holds.LegalHoldActive:
        return  # then a deletion only hides
    erase_created_originals(uid, created)


@asynccontextmanager
async def _turn(uid: str) -> AsyncIterator[None]:
    """One late upload at a time for each account, and two for each process."""
    if not _slots.acquire(blocking=False):
        raise Refused('process_busy')
    try:
        token = await run_blocking(db_executor, claim_late_rollover_account, uid)
        if token is None:
            raise Refused('account_busy')
        try:
            yield
        finally:
            await run_blocking(db_executor, release_late_rollover_account, uid, token)
    finally:
        _slots.release()


async def accept(
    *,
    store: Any,
    uid: str,
    sid: str,
    cid: str,
    source: str,
    device: str | None,
    content_id: str,
    clock: tuple | None,
    paths: list[str],
    pin: EnginePin | None,
    admit: Callable[..., Awaitable[JSONResponse | None]] | None,
    minutes: Any = None,
) -> JSONResponse | None:
    """The answer for one late upload, or None to keep the refusal. Never raises.

    ``pin`` is None for an account that the route left on Python. ``minutes`` is what it has left to transcribe.
    """
    if admit is None or pin is not None and not pin.admits_go or not device:
        return None
    owner, deadline = pin or late_rollover_python.UNREAD, time.monotonic() + WORK_SECONDS
    upload = Upload(store, uid, sid, cid, source, device, owner, tuple(paths), deadline)
    outcome = None
    try:
        if not await run_blocking(db_executor, enabled, uid):
            return None
        if pin is None and not await run_blocking(db_executor, late_rollover_python.enabled, uid):
            return None
        outcome = 'failed'
        # Under its own id: a Go receipt under the file's id would make this look like a recording that Go holds.
        late_id = hashlib.sha256(f'late-rollover-v1:{content_id}'.encode()).hexdigest()
        async with _turn(uid):
            if pin is None:
                owner, taken = await run_blocking(
                    db_executor, late_rollover_python.owner_and_receipt, store, uid, late_id
                )
                if owner.engine != 'python':
                    raise Refused('changed')
                upload = replace(upload, pin=owner, taken=taken)
                admit = late_rollover_python.admission(admit, late_id, cid)
            try:
                response, outcome = await _accept(upload, content_id, late_id, clock, paths, admit, minutes)
            except (Refused, BatchPrivacyBlocked, go_session.AdmissionPrivacyBlocked) as error:
                reason = error.args[0] if isinstance(error, Refused) else 'deleted'
                # With this many conversations or deletions, a deletion may be the reason too.
                if reason in ('deleted', 'many_deletions', 'many_conversations'):
                    await run_blocking(storage_executor, erase_deleted_originals, uid, paths)
                raise
        return response
    except (Refused, Unclear) as error:
        outcome = error.args[0] if error.args else 'audio'
    except (BatchPrivacyBlocked, go_session.AdmissionPrivacyBlocked):
        outcome = 'deleted'
    except ArtifactReadLimit:
        outcome = 'slow' if time.monotonic() >= upload.deadline else 'too_large'
    except Exception as error:
        logger.warning('event=late_rollover outcome=failed exception_type=%s', type(error).__name__)
    finally:
        if outcome is not None:
            uploads.labels(outcome).inc()
    return None


async def erase_left_behind(uid: str, paths: list[str], response: JSONResponse) -> None:
    """For an upload whose own conversation was deleted: the route refuses it before ``accept``. Never raises."""
    try:
        if response.status_code != 409:
            return
        if not str(json.loads(bytes(response.body)).get('code')).endswith('_privacy_blocked'):
            return
        if await run_blocking(db_executor, enabled, uid):
            await run_blocking(storage_executor, erase_deleted_originals, uid, paths)
    except Exception as error:
        logger.warning('event=late_rollover outcome=not_erased exception_type=%s', type(error).__name__)


async def _accept(
    upload: Upload, content_id: str, late_id: str, clock, paths, admit, minutes
) -> tuple[JSONResponse, str]:
    ahead = phone_clock_ahead(clock)
    if ahead is None or abs(ahead) > CLOCK_LIMIT_SECONDS:
        raise Refused('clock')
    receipt, answered = None, upload.taken
    if not upload.python:
        receipt = await run_blocking(sync_executor, go_session.committed_receipt, upload.uid, upload.pin.epoch, late_id)
        if receipt is None:
            answered = await run_blocking(db_executor, late_rollover_python.took, upload.store, upload.uid, late_id)
    if answered:
        if not await run_blocking(storage_executor, _still_stored, upload):
            raise Refused('not_stored')
        response = await late_rollover_python.replay(admit, late_id, upload.pin)
        if response is None or response.status_code >= 300:
            raise Refused('admission_refused')
        handoff_committed()
        return response, 'python_repeated'
    if receipt is not None:
        if receipt['status'] == 'failed':
            raise Refused('go_failed')  # the phone keeps its file either way, but a 202 marks it as uploaded
        if await run_blocking(storage_executor, _still_stored, upload):
            handoff_committed()
            return start_response(receipt), 'repeated'
        upload = replace(upload, taken=True)
    file_ids = (await run_blocking(sync_executor, compute_sync_content_ids, upload.uid, paths))[1]
    if not await run_blocking(db_executor, claim_late_rollover_files, file_ids):
        raise Refused('busy')
    audio, times = await run_blocking(sync_executor, _decode, paths)
    files = [_span(at, pcm) for at, pcm in audio]
    total = _total(files)
    created: list[tuple[str, int]] = []
    sent: list[Span] = []
    if clock[1] - min(start for start, _ in files) > RECEIPT_RETENTION.total_seconds():
        upload = replace(upload, expired=await run_blocking(db_executor, old_enabled, upload.uid))
        if upload.python and not upload.expired:
            raise Refused('no_units')
    try:
        found = await run_blocking(db_executor, compare, upload, files)
        cuts, kinds, outcome = [], {}, 'repeated'
        if not upload.taken:
            nothing = (0.0,) * len(times)
            doubt = Doubt(0.0, nothing, nothing, 0.0)
            if upload.by_words:
                doubt = await run_blocking(sync_executor, _doubtful_speech, audio, times, found)
            cuts, kinds, outcome = await run_blocking(sync_executor, _missing_speech, audio, times, found, doubt)
        if upload.python:
            cuts = [part for at, pcm in cuts for part in _parts(at, pcm)]
        sent = [_span(at, pcm) for at, pcm in cuts]
        if cuts:
            await run_blocking(db_executor, _check_target, upload, sent, found, clock[1])
            await run_blocking(storage_executor, _check_doubles, upload, sent, found)
        keys, made, held = [], [], nullcontext()
        if upload.python:
            starts = [at for at, _ in cuts]
            made = late_rollover_python.conversations(upload.uid, upload.source, upload.device, late_id, starts)
            if cuts:
                held = late_rollover_python.allowance(upload.uid, _total(sent), minutes)
        else:
            keys = [go_session.chunk_key(upload.uid.encode(), audio_unit(at, pcm).wav, at) for at, pcm in cuts]
        wide = not upload.python and (bool(cuts) or upload.taken)  # Python joins the speech to no other conversation
        async with held:
            if not await run_blocking(
                storage_executor,
                archive_upload_originals,
                upload.uid,
                upload.cid,
                content_id,
                paths,
                _links(found, keys, wide, made),
                keys,
                created,
                partial(_in_time, upload),
            ):
                raise Refused('not_stored')
            if not cuts:
                await run_blocking(db_executor, _compare_again, upload, files, found, created, wide)
                handoff_committed()
                response = start_response(receipt) if receipt is not None else covered_response()
            else:
                response = await _send(upload, late_id, cuts, files, found, created, admit, old=_is_old(sent, clock[1]))
    except BaseException as error:
        seconds.labels('refused').inc(total)
        if isinstance(error, (Refused, Unclear)) and error.args[0] in KEPT_SPEECH:
            seconds.labels(error.args[0]).inc(error.args[1] if len(error.args) > 1 else _total(sent))
        if created and isinstance(error, Exception):
            await run_blocking(storage_executor, _erase_if_deleted, upload, files, created)
        raise
    for kind, value in kinds.items():
        seconds.labels('python_sent' if upload.python and kind == 'sent' else kind).inc(max(0.0, value))
    if upload.python:
        return response, f'python_{outcome}'
    return response, f'old_{outcome}' if upload.expired and not upload.taken else outcome


async def _send(upload: Upload, late_id: str, cuts, files, found: Found, created, admit, *, old: bool) -> JSONResponse:
    refusal = 'admission_refused'

    def decode(maximum: float):
        nonlocal refusal
        try:
            for at, pcm in cuts:
                unit: AudioUnit = audio_unit(at, pcm)
                if unit.duration_seconds > maximum:
                    raise Refused('too_large')
                yield unit
            # Nothing has left yet. Ownership, deletion, privacy, the switch and what is there must all still hold.
            now = _compare_again(upload, files, found, created, wide=not upload.python)
            _check_doubles(upload, [_span(at, pcm) for at, pcm in cuts], now)
            _in_time(upload)
        except (Refused, Unclear) as error:
            refusal = error.args[0]
            raise

    # Without the v3 mark Go would make an ordinary card, and admission reads the switch for itself.
    response = await admit(content_id=late_id, decode=decode, routing_pin=upload.pin, v3_required=old)
    if response is None or response.status_code >= 300:
        raise Refused(refusal)
    handoff_committed()
    return response
