"""Late audio that the phone sends under the first session of a recording, though silence has since split it.

The phone keeps the first session's id for the whole recording. After a split it names the later conversation, so the
two do not match, and audio over an hour old is refused (409) again every day, though it may exist nowhere else.

For an account the switch admits, this finds which of that time finished units already hold, stores the files exactly
as they came, and sends only the missing speech to Go, as a conversation of its own. It never adds to a conversation
that exists. Whenever it cannot tell, the answer stays the refusal, and the phone keeps the audio.

Nothing is transcribed twice. The same upload gets the status of its first receipt. The same audio in another bundle
finds what Go holds of that time: heard audio counts as there, and audio Go has not finished refuses the upload.
Go's log is the lasting record; the claim on the files only covers two requests at the same moment.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from fastapi.responses import JSONResponse
from prometheus_client import Counter

from config import reliability_experiments
from config.record_audio import record_identity
from config.record_wal_duplicate import MERGE_TARGET_FIELD
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_engine_pin import EnginePin, read_pin
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key, read_batch_owner_snapshot
from database.late_rollover_reads import deletions_since
from database.missing_target_placement_reads import rows_touching
from database.record_wal_duplicate import AuthorityReads, PointReads
from database.sync_record_wait_cache import claim_late_rollover_files
from utils.batch_pipeline import go_session
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.audio import RATE, AudioUnit, audio_unit
from utils.batch_pipeline.capture_decode import decode_units
from utils.batch_pipeline.intake_support import start_response
from utils.batch_pipeline.record_gap_fill import wav_pcm
from utils.batch_pipeline.recording_coverage import (
    MAX_AUDIO_SECONDS,
    MIN_GAP_SECONDS,
    Unclear,
    live_sound_spans,
    phone_clock_offset,
    staged_seconds,
    uncovered,
    unit_spans,
    word_spans,
)
from utils.capture.batch_coverage import covered_response
from utils.conversations.v3 import triggers as v3_triggers
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor
from utils.other.storage import archive_upload_originals
from utils.stt.local_vad import offline_pcm_speech_segments
from utils.sync.content_id import compute_sync_content_ids
from utils.sync.record_token_lease import handoff_committed

logger = logging.getLogger(__name__)

OWNER = 'batch_live_v1'
Span = tuple[float, float]
# File times are used as they are, so that a repeat compares the same times. A phone further off is refused.
CLOCK_LIMIT_SECONDS = 5.0
# No more than this, and no more than what is already there, is stored but not transcribed.
LEFTOVER_SECONDS = 10.0
# Go joins sessions of one phone up to this far apart (session.CaptureGap), and stored ends may miss trailing audio.
NEAR_SECONDS = 120.0
MAX_RANGE_SECONDS = 12 * 3600  # the longest recording
MAX_CONVERSATIONS = 16
MAX_READS = 400
DAY_SECONDS = 86400.0
# From this age Go marks a v3 recording historical (rules/assign_session.go): no push, webhook, app or task for it.
QUIET_AFTER_SECONDS = 3 * DAY_SECONDS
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

OUTCOMES = (
    # Accepted: nothing was missing, only silence was, only a few seconds were, speech was sent, or it was before.
    'covered',
    'silent',
    'leftover',
    'sent',
    'repeated',
    # Refused as before.
    'admission_refused',
    'audio',
    'busy',
    'changed',
    'clock',
    'deleted',
    'failed',
    'go_held',
    'go_unavailable',
    'go_unfinished',
    'has_words',
    'inside_recording',
    'live_sound',
    'many_conversations',
    'no_units',
    'not_stored',
    'not_this_recording',
    'not_v3',
    'other_conversation',
    'restricted',
    'too_large',
    'unfinished',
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
# Missing speech the phone keeps, because sending it could double words or grow a finished recording.
KEPT_SPEECH = ('has_words', 'inside_recording', 'live_sound')
for _kind in ('covered', 'sent', 'silent', 'leftover', *KEPT_SPEECH, 'refused'):
    seconds.labels(_kind)


class Refused(Exception):
    """This upload keeps the refusal it gets today. The argument is the outcome to count."""


@dataclass(frozen=True)
class Upload:
    store: Any
    uid: str
    sid: str
    cid: str
    source: str
    device: str
    pin: EnginePin


@dataclass(frozen=True)
class Found:
    """What is known of the files' time. Compared again right before anything is sent."""

    generation: int
    covered: tuple[Span, ...]
    unproven: tuple[Span, ...]  # another conversation was recorded then, and nothing shows if it is this audio
    recordings: tuple[tuple[float, float, bool], ...]  # Go adds a chunk to these; True: only when inside them
    neighbours: tuple[str, ...]
    live: dict[str, dict] = field(default_factory=dict, compare=False, repr=False)  # rows recorded live near the files


def enabled(uid: str) -> bool:
    """Off the event loop only: there the first check of an account may miss its rule."""
    return reliability_experiments.enabled(reliability_experiments.LATE_ROLLOVER_UPLOAD_FLAG_KEY, uid)


def _at(value: float) -> datetime:
    return datetime.fromtimestamp(value, timezone.utc)


def _time(value: Any, default: float) -> float:
    return value.timestamp() if isinstance(value, datetime) else default


def _touches(span: Span, files: list[Span], margin: float = -MIN_GAP_SECONDS) -> bool:
    """Whether they share time. File names have whole seconds, so a shared second or two is only a boundary."""
    return any(span[0] - margin <= end and span[1] + margin >= start for start, end in files)


def _row_span(row: dict) -> Span:
    return _time(row.get('started_at'), 0.0), _time(row.get('finished_at'), float('inf'))


def _may_hold(marker: dict, files: list[Span]) -> bool:
    """Whether a deleted conversation may have held this audio. Its marker has no end, only a longest length."""
    # Older markers have only the creation, at most half an hour after the start (session_recovery.go).
    start = _time(marker.get('started_at'), _time(marker.get('created_at'), 0.0) - 3600)
    if marker.get('has_merged_sources') or start <= 0:
        return True
    return any(start <= end + NEAR_SECONDS and start >= begin - MAX_RANGE_SECONDS for begin, end in files)


def _same_phone(row: dict, upload: Upload) -> bool:
    return row.get('source') == upload.source and row.get('client_device_id') == upload.device


def _closed_live(row: dict) -> bool:
    return row.get('record_lane_owner') == OWNER and bool(row.get('record_audio_closed'))


def compare(upload: Upload, files: list[Span]) -> Found:
    """Read once what every conversation, deletion and Go piece says about the files' time. Metadata only."""
    low, high = min(start for start, _ in files), max(end for _, end in files)
    if high - low > MAX_RANGE_SECONDS:
        raise Refused('too_large')
    client, uid = upload.store.client, upload.uid
    rows = rows_touching(client, uid, _at(low - NEAR_SECONDS), _at(high + NEAR_SECONDS))
    markers = deletions_since(client, uid, _at(low))
    if rows is None or markers is None:
        raise Refused('many_conversations')
    if any(row.get('deleted') for row in rows) or any(_may_hold(marker, files) for marker in markers):
        raise Refused('deleted')
    # A v3 card only shows recordings, and they are in the list themselves.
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
        if account_recording_policy_denies(snapshots['user']):
            raise Refused('restricted')
        covered, unproven, recordings, neighbours, live = [], [], [], [], {}
        for key in sorted(ids):
            row, span = snapshots['conversations'][key], _row_span(snapshots['conversations'][key])
            same_phone = _same_phone(row, upload)
            same_recording = (row.get('external_data') or {}).get('recording_origin_id') == upload.sid and same_phone
            if key == upload.cid and not (
                same_recording and _closed_live(row) and row.get('private_cloud_sync_enabled') is True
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
                    held = unit_spans(tx, uid, key, low, high)
                covered.extend(held or ())
                if held is None and touches:
                    if same_recording:
                        raise Refused('no_units')
                    unproven.append(span)
            elif touches:
                unproven.append(span)
        return Found(generation, tuple(covered), tuple(unproven), tuple(recordings), tuple(neighbours), live)

    found = upload.store.run_read_only(read)
    heard, waiting = _go_pieces(upload, (upload.cid, *found.neighbours), low, high)
    if any(_touches(span, files) for span in waiting):
        raise Refused('go_unfinished')
    if ONE_IPHONE.fullmatch(upload.device):
        return replace(found, covered=found.covered + heard)
    return replace(found, unproven=found.unproven + heard)


def _go_pieces(upload: Upload, conversations, low: float, high: float) -> tuple[tuple[Span, ...], tuple[Span, ...]]:
    """What Go has heard of this phone's time, and what it holds without having heard it."""
    spans, heard = {}, set()
    for cid in conversations:
        pieces = go_session.pieces(upload.uid, cid, upload.source, upload.device, low, high)
        if pieces is None:
            raise Refused('go_unavailable')
        for piece in pieces:
            spans[piece['key']] = (float(piece['start']), float(piece['end']))
            if piece['state'] in HEARD:
                heard.add(piece['key'])
    return (
        tuple(sorted(span for key, span in spans.items() if key in heard)),
        tuple(sorted(span for key, span in spans.items() if key not in heard)),
    )


def _decode(paths: list[str]) -> list[tuple[float, bytes]]:
    """The upload as the ordinary path decodes it. The files stay: the refusal may still need them."""
    if sum(staged_seconds(path) for path in paths) > MAX_AUDIO_SECONDS:
        raise Refused('too_large')
    with tempfile.TemporaryDirectory(dir=Path(paths[0]).parent) as directory:
        links = [str(Path(directory) / Path(path).name) for path in paths]
        for path, link in zip(paths, links):
            os.link(path, link)
        audio = [(unit.capture_at, wav_pcm(unit.wav)) for unit in decode_units(links)]
    if not audio:
        raise Refused('audio')
    return audio


def _span(at: float, pcm: bytes) -> Span:
    return at, at + len(pcm) / 2 / RATE


def _total(spans) -> float:
    return sum(end - start for start, end in spans)


def _missing_speech(audio, found: Found) -> tuple[list[tuple[float, bytes]], float]:
    """The missing stretches with speech, cut at their own time, and how many seconds are missing in all."""
    cuts, missing = [], 0.0
    for at, pcm in audio:
        for start, end in uncovered(*_span(at, pcm), found.covered):
            missing += end - start
            piece = pcm[round((start - at) * RATE) * 2 : round((end - at) * RATE) * 2]
            if offline_pcm_speech_segments(piece):
                cuts.append((start, piece))
    return cuts, missing


def _check_target(upload: Upload, cuts: list[Span], found: Found, arrived_at: float) -> None:
    """Refuse speech that would double, join a conversation that exists, or announce an old one as new."""
    if any(_touches(span, cuts) for span in found.unproven):
        raise Refused('other_conversation')
    for start, end in cuts:
        for left, right, closed in found.recordings:
            if left <= end and right >= start and not (closed and (start < left or end > right)):
                raise Refused('inside_recording')
    if arrived_at - min(start for start, _ in cuts) <= DAY_SECONDS:
        return
    if arrived_at - max(end for _, end in cuts) <= QUIET_AFTER_SECONDS:
        raise Refused('wait_for_quiet')
    if not v3_triggers.admits_new(upload.uid, {'source': upload.source}):
        raise Refused('not_v3')


def _check_doubles(upload: Upload, cuts: list[Span], found: Found) -> None:
    """Refuse speech that a live recording may already have, though no finished unit holds it."""
    if any(_touches(span, cuts) for row in found.live.values() for span in word_spans(upload.uid, row)):
        raise Refused('has_words')
    if any(_touches(span, cuts) for key in found.live for span in live_sound_spans(upload.uid, key)):
        raise Refused('live_sound')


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
) -> JSONResponse | None:
    """The answer for one late upload, or None to keep the refusal. Never raises."""
    if admit is None or pin is None or not pin.admits_go or not device:
        return None
    outcome = None
    try:
        if not await run_blocking(db_executor, enabled, uid):
            return None
        outcome = 'failed'
        upload = Upload(store, uid, sid, cid, source, device, pin)
        response, outcome = await _accept(upload, content_id, clock, paths, admit)
        return response
    except (Refused, Unclear) as error:
        outcome = error.args[0] if error.args else 'audio'
    except (BatchPrivacyBlocked, go_session.AdmissionPrivacyBlocked):
        outcome = 'deleted'
    except ArtifactReadLimit:
        outcome = 'too_large'
    except Exception as error:
        logger.warning('event=late_rollover outcome=failed exception_type=%s', type(error).__name__)
    finally:
        if outcome is not None:
            uploads.labels(outcome).inc()
    return None


async def _accept(upload: Upload, content_id: str, clock, paths, admit) -> tuple[JSONResponse, str]:
    offset = phone_clock_offset(clock)
    if offset is None or abs(offset) > CLOCK_LIMIT_SECONDS:
        raise Refused('clock')
    # Under its own id: a Go receipt under the file's id would make this look like a recording that Go holds.
    late_id = hashlib.sha256(f'late-rollover-v1:{content_id}'.encode()).hexdigest()
    receipt = await run_blocking(sync_executor, go_session.committed_receipt, upload.uid, upload.pin.epoch, late_id)
    if receipt is not None:
        handoff_committed()
        return start_response(receipt), 'repeated'
    file_ids = (await run_blocking(sync_executor, compute_sync_content_ids, upload.uid, paths))[1]
    if not await run_blocking(db_executor, claim_late_rollover_files, file_ids):
        raise Refused('busy')
    audio = await run_blocking(sync_executor, _decode, paths)
    files = [_span(at, pcm) for at, pcm in audio]
    total = _total(files)
    try:
        found = await run_blocking(db_executor, compare, upload, files)
        cuts, missing = await run_blocking(sync_executor, _missing_speech, audio, found)
        if missing <= min(LEFTOVER_SECONDS, total - missing):
            cuts = []
            outcome = 'leftover' if missing else 'covered'
        else:
            outcome = 'sent' if cuts else 'silent'
        sent = [_span(at, pcm) for at, pcm in cuts]
        if cuts:
            await run_blocking(db_executor, _check_target, upload, sent, found, clock[1])
            await run_blocking(storage_executor, _check_doubles, upload, sent, found)
        keys = [go_session.chunk_key(upload.uid.encode(), audio_unit(at, pcm).wav, at) for at, pcm in cuts]
        # A session is named after its first chunk, so these are the conversations whose deletion must erase the files.
        links = [*found.neighbours, *(f'bss_{key}' for key in keys)]
        if not await run_blocking(
            storage_executor, archive_upload_originals, upload.uid, upload.cid, content_id, paths, links
        ):
            raise Refused('not_stored')
        if not cuts:
            handoff_committed()
            response = covered_response()
        else:
            response = await _send(upload, late_id, cuts, files, found, admit)
    except BaseException as error:
        seconds.labels('refused').inc(total)
        if isinstance(error, (Refused, Unclear)) and error.args[0] in KEPT_SPEECH:
            seconds.labels(error.args[0]).inc(_total(sent))
        raise
    seconds.labels('covered').inc(total - missing)
    seconds.labels('sent').inc(_total(sent))
    seconds.labels('leftover' if outcome == 'leftover' else 'silent').inc(missing - _total(sent))
    return response, outcome


async def _send(upload: Upload, late_id: str, cuts, files, found: Found, admit) -> JSONResponse:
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
            now = compare(upload, files)
            if not enabled(upload.uid) or now != found:
                raise Refused('changed')
            _check_doubles(upload, [_span(at, pcm) for at, pcm in cuts], now)
        except (Refused, Unclear) as error:
            refusal = error.args[0]
            raise

    response = await admit(content_id=late_id, decode=decode, routing_pin=upload.pin)
    if response is None or response.status_code >= 300:
        raise Refused(refusal)
    handoff_committed()
    return response
