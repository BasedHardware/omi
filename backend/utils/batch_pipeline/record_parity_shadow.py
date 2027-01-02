"""Compare workerd's read-only Record prepare with Python's own units (SCA-11601 PR-5). Default off.

``GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED=shadow:N`` samples N% of recordings. Only the exact value
``true`` is the live route, so one setting can never do both. All processes together start at most ``MAX_RECORDS``.

Admission hands over what it already proved and never waits. One comparison runs per process; a sampled recording
that finds it taken is not compared. Prepare writes nothing and calls no vendor, and nothing here can commit: the
reply is hashed against Python's audio and dropped. Only closed label values leave this module.

It outlives admission, so the owner can delete the recording meanwhile. The live privacy authority, legal holds
included, is read before prepare and before every object read here; workerd does the same for its own read. A refusal
ends the comparison.

workerd checks Python's ``inventory_digest`` itself and refuses a different listing. Each ``chunk_key`` binds the
SHA-256 of one 30-minute WAV, so equal keys prove equal PCM, length and unit cuts; ``record_ranges`` carry the clock.
"""

import asyncio
import contextvars
import hashlib
import logging
import struct
import threading
import time

from prometheus_client import Counter, Histogram

from config.audio_archive import derived_audio_bucket
from config.capture_retention import RETAINED_AT
from config.go_batch import record_parity_sample_percent, session_log_configured
from config.record_wal_storage import canonical_regional_bucket
from database import legal_holds, redis_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from utils.batch_pipeline import go_native_record, go_session
from utils.batch_pipeline.go_transport import AdmissionFailure, GoAdmissionUnavailable
from utils.batch_pipeline.source_audio import read_reference
from utils.executors import db_executor, run_blocking, start_background_task, storage_executor
from utils.other.storage import private_cloud_sync_bucket

logger = logging.getLogger(__name__)

RATE = go_native_record.SAMPLE_RATE
UNIT_FRAMES = 1800 * RATE  # recordaudio.maxFrames
LONG_SECONDS = 1800
HALF_SAMPLE = 0.5 / RATE
NAME_ROUNDING_SECONDS = 0.001  # Object names carry milliseconds; v2_start is exact.
DEADLINE_SECONDS = 600
MAX_RECORDS = 2000
# Shared by every process, and never expires: an expiry would start the sample again. A new run needs a new name.
CAP_KEY = 'record_parity_shadow:started:v1'

OUTCOMES = (
    'match',
    'clock_rounding',
    'inventory_mismatch',
    'pcm_mismatch',
    'go_busy',
    'go_timeout',
    'go_refused',
    'fenced',
    'cap_reached',  # At most once per process, which then stops offering.
    'error',
)
_LABELS = ['protection', 'bucket']
COMPARED = Counter(
    'omi_batch_pipeline_record_parity_shadow_total',
    'Sampled sealed recordings compared with a read-only workerd prepare',
    ['outcome', *_LABELS],
)
PREPARE_SECONDS = Histogram(
    'omi_batch_pipeline_record_parity_shadow_prepare_seconds',
    'Wall clock of one workerd prepare that got a read slot, against its 25 s limit',
    _LABELS,
    buckets=(0.5, 1, 2.5, 5, 10, 15, 20, 25, 30),
)
for _protection in ('standard', 'enhanced'):
    for _bucket in ('short', 'long'):
        PREPARE_SECONDS.labels(_protection, _bucket)
        for _outcome in OUTCOMES:
            COMPARED.labels(_outcome, _protection, _bucket)

# What only the off live switch declines. Anything else workerd would never be asked to read.
_SWITCH_ONLY = {None, 'external_route', 'server_batch_only_declared'}
# No answer from workerd's handler: this says nothing about the recording.
_NO_ANSWER = {
    AdmissionFailure.PREFLIGHT,
    AdmissionFailure.IDENTITY,
    AdmissionFailure.CONNECT,
    AdmissionFailure.TRANSPORT,
    AdmissionFailure.RECEIPT_BODY,
}
_slot = threading.BoundedSemaphore(1)
_capped = threading.Event()


def sampled(content) -> bool:
    percent = record_parity_sample_percent()
    return int(hashlib.sha256(f'record-parity:{content}'.encode()).hexdigest()[:8], 16) % 100 < percent


def claim_record() -> bool:
    """Take one of the ``MAX_RECORDS`` places. Redis not answering raises, and so reads nothing."""
    with redis_db.bounded_redis():
        if int(redis_db.request_deadline_redis_client().incr(CAP_KEY)) <= MAX_RECORDS:
            return True
    _capped.set()
    return False


def privacy_fence(store, pending):
    """A live, uncached check that raises BatchPrivacyBlocked once this recording's audio must not be read."""
    client = getattr(store, 'customer_client', None) or store.client
    uid, conversation_id = pending['owner_id'], pending['conversation_id']

    def check():
        rows, users = {}, []
        assert_batch_write_allowed(
            client,
            None,
            uid,
            conversation_ids=(conversation_id,),
            expected_generation=pending['privacy_generation'],
            live_conversations_out=rows,
            live_user_out=users,
            live=True,
        )
        row, user = rows[conversation_id].to_dict() or {}, users[0].to_dict() or {}
        hold = legal_holds.read_legal_hold(uid, firestore_client=client)  # Malformed raises, and permits nothing.
        if (hold and hold['active']) or any(
            (user.get('legal_hold'), user.get('legal_hold_active'), row.get('legal_hold'))
        ):
            raise BatchPrivacyBlocked('legal_hold')
        # A merged row passes the authority through its redirect, but its own audio is no longer this recording's.
        if (
            not row.get('private_cloud_sync_enabled')
            or any(row.get(field) for field in ('deleted', 'is_deleted', 'discarded', 'uses_custom_stt'))
            or RETAINED_AT in row
        ):
            raise BatchPrivacyBlocked('recording_privacy_changed')

    return check


class _FencedChunks(list):
    """Checks the fence before the walk takes each chunk, and so before it reads that chunk's object."""

    def __init__(self, chunks, fence):
        super().__init__(chunks)
        self._fence = fence

    def __iter__(self):
        for chunk in super().__iter__():
            self._fence()
            yield chunk


def offer(store, pending, current, chunks, units, finishes, artifacts, protection, untrusted_pin, walk_units):
    """Offer one recording whose audio admission has proven. Never raises and never waits."""
    try:
        if _capped.is_set() or not sampled(pending['record_content_id']):
            return
        uid, conversation_id = pending['owner_id'], pending['conversation_id']
        allowed = {private_cloud_sync_bucket, derived_audio_bucket(), canonical_regional_bucket()}
        client, key = artifacts.client, artifacts.key_for_owner(uid)
        start(
            uid,
            pending,
            current,
            chunks,
            units,
            go_session.retained_tail(chunks, private_cloud_sync_bucket, finishes),
            lambda ref: read_reference(client, ref, uid, conversation_id, allowed, key, source_metadata=True),
            lambda placed: walk_units(
                uid, conversation_id, placed, client, key, record_source_proof=True, unit_seconds=1800
            ),
            protection.level,
            privacy_fence(store, pending),
            untrusted_pin=untrusted_pin,
        )
    except Exception:
        logger.warning('event=record_parity_shadow outcome=not_started')


def start(uid, pending, current, chunks, units, tail, read, walk, protection, fence, *, untrusted_pin=False):
    """Schedule one comparison, or return when this recording or this moment is not for it. Never waits."""
    reason = go_native_record.ineligible(pending, current, None, untrusted_pin=untrusted_pin, retained=True)
    if reason not in _SWITCH_ONLY or not session_log_configured():
        return
    labels = (
        'standard' if protection == 'standard' else 'enhanced',
        'long' if sum(duration for _, duration, _ in units) >= LONG_SECONDS else 'short',
    )
    source = {
        'revision': current['record_upload_revision'],
        'tail': tail,
        'meta': {
            'engine_epoch': 1,  # Required, and never stored: prepare writes nothing.
            'privacy_generation': pending['privacy_generation'],
            'language': 'multi',
            'source': current.get('source') or 'omi',
            'client_device_id': current.get('client_device_id') or '',
            'conversation_id': pending['conversation_id'],
            'is_locked': False,
            'fresh': True,
            'untrusted_capture': False,
        },
    }
    if not _slot.acquire(blocking=False):
        return

    def fenced_read(ref):
        fence()
        return read(ref)

    def fenced_walk(placed):
        return walk(_FencedChunks(placed, fence))

    comparison = _run(uid, source, chunks, list(units), fenced_read, fenced_walk, fence, labels)
    try:
        # An empty context: these reads must not land in the admission's own stage and read metrics.
        contextvars.Context().run(start_background_task, comparison, name='record_parity_shadow')
    except Exception:
        comparison.close()
        _slot.release()
        raise


async def _run(uid, source, chunks, units, read, walk, fence, labels):
    outcome = 'error'
    try:
        comparison = _compare(uid, source, chunks, units, read, walk, fence, labels)
        outcome = await asyncio.wait_for(comparison, DEADLINE_SECONDS)
    except BatchPrivacyBlocked:
        outcome = 'fenced'
    except Exception as error:
        # The type only. The text can quote an object.
        logger.warning('event=record_parity_shadow outcome=error type=%s', type(error).__name__)
    finally:
        _slot.release()
    COMPARED.labels(outcome, *labels).inc()


async def _compare(uid, source, chunks, units, read, walk, fence, labels):
    if not await run_blocking(db_executor, claim_record):
        return 'cap_reached'
    await run_blocking(db_executor, fence)
    began = time.monotonic()
    prepared, refused = None, 'error'
    try:
        prepared = await run_blocking(storage_executor, go_session.RetainedRecord, uid, source, False)
    except GoAdmissionUnavailable as error:
        refused = _refusal(error)
    if prepared is not None or refused not in ('go_busy', 'fenced', 'error'):
        PREPARE_SECONDS.labels(*labels).observe(time.monotonic() - began)
    if prepared is None:
        return refused
    wire = prepared.wire
    keys, starts = wire['chunk_keys'], [span['start'] for span in wire['record_ranges']]
    drift = await _drift(uid, keys, starts, units, read)
    if drift is not None and drift <= HALF_SAMPLE:
        return 'match'
    exact = [(chunk.get('span') or {}).get('start', chunk['timestamp']) for chunk in chunks]
    if all(at == chunk['timestamp'] for at, chunk in zip(exact, chunks)):
        return 'pcm_mismatch'
    if drift is not None and drift <= NAME_ROUNDING_SECONDS:
        return 'clock_rounding'  # The same samples, placed by the rounded name.
    # Rounding can also move an overlap cut by a few samples. Walk again on the clock Go uses.
    placed = sorted(({**c, 'timestamp': at} for at, c in zip(exact, chunks)), key=lambda c: c['timestamp'])
    iterator, units = walk(placed), []
    while unit := await run_blocking(storage_executor, next, iterator, None):
        units.append(unit)
    drift = await _drift(uid, keys, starts, units, read)
    return 'clock_rounding' if drift is not None and drift <= HALF_SAMPLE else 'pcm_mismatch'


def _refusal(error):
    if isinstance(error, go_session.AdmissionPrivacyBlocked):
        return 'fenced'
    if error.rejection == 'record_busy':
        return 'go_busy'
    if error.rejection == 'record_timeout' or error.reason is AdmissionFailure.TIMEOUT:
        return 'go_timeout'
    if error.rejection == 'record_inventory':
        return 'inventory_mismatch'
    if error.rejection == 'privacy_unavailable':
        return 'error'  # workerd could not read the privacy authority.
    return 'error' if error.reason in _NO_ANSWER else 'go_refused'


async def _drift(uid, keys, starts, units, read):
    """The largest start difference once every unit's PCM is equal; None when any PCM differs."""
    digests = _Digests(units, read)
    if digests.gap:
        return None  # Go never fills a hole, so it cannot have read the same samples.
    for _, _, refs in units:
        for ref in refs:
            await run_blocking(storage_executor, digests.add, ref)
    if len(digests.done) != len(keys):
        return None
    owner = uid.encode()
    origin = units[0][0]
    worst = 0.0
    for index, (key, at, digest) in enumerate(zip(keys, starts, digests.done)):
        if go_session.chunk_key_of(owner, digest, at) != key:
            return None
        worst = max(worst, abs(origin + index * (UNIT_FRAMES / RATE) - at))
    return worst


class _Digests:
    """SHA-256 of each 30-minute WAV, one source object in memory at a time."""

    def __init__(self, units, read):
        self.read, self.done = read, []
        self.gap, self.left, self.room = False, 0, 0
        self.hash, self.identity, self.source = hashlib.sha256(), None, b''
        end = None
        for start, duration, refs in units:
            cursor = 0
            for ref in refs:
                self.gap |= ref['start_frame'] != cursor
                cursor = ref['start_frame'] + ref['frames']
                self.left += ref['frames']
            self.gap |= end is not None and round((start - end) * RATE) != 0
            end = start + duration

    def add(self, ref):
        identity = (ref['bucket'], ref['path'], int(ref['generation']))
        if identity != self.identity:
            self.identity, self.source = None, b''
            source = self.read({'path': ref['path'], 'bucket': ref['bucket'], 'generation': int(ref['generation'])})
            if hashlib.sha256(source).hexdigest() != ref['pcm_sha256']:
                raise ValueError('retained source changed')
            self.identity, self.source = identity, source
        offset = ref['offset_frame'] * 2
        piece = memoryview(self.source)[offset : offset + ref['frames'] * 2]
        if len(piece) != ref['frames'] * 2:
            raise ValueError('record unit reference exceeds its source')
        while piece:
            if not self.room:
                self.room = min(self.left, UNIT_FRAMES)
                self.hash = hashlib.sha256(wav_header(self.room * 2))
            part, piece = piece[: self.room * 2], piece[self.room * 2 :]
            self.hash.update(part)
            self.room -= len(part) // 2
            self.left -= len(part) // 2
            if not self.room:
                self.done.append(self.hash.digest())


def wav_header(size):
    """The 44 bytes workerd's recordWAV writes before ``size`` bytes of PCM16 mono."""
    return struct.pack(
        '<4sI8sIHHIIHH4sI', b'RIFF', size + 36, b'WAVEfmt ', 16, 1, 1, RATE, RATE * 2, 2, 16, b'data', size
    )
