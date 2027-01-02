"""Count what parts custody (``recording_parts.take``) would do with refused late uploads (SCA-11601). Temporary.

``SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT`` is the share of refusals sampled, and the kill switch: 1 by default, 0 is off.
For that share of ``session_mismatch`` and ``audio_coverage_unproven`` refusals it copies one file's bytes into memory
and, after the answer is decided, runs the same ownership checks, cutter and coverage check as ``take``. It never changes the
answer and never writes a receipt, an object or a row. One upload at a time per process; anything over a limit is
dropped.

Metrics carry only a branch, an outcome and a length bucket. Nothing here can raise into the request.
"""

import asyncio
import hashlib
import logging
import os
from pathlib import Path
import random
import threading
import time

from google.api_core.exceptions import NotFound
from prometheus_client import Counter

from config.batch_pipeline_record_wal_handoff import part_shadow_percent
from database import legal_holds, rpc_deadline
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline import go_session, record_wal_handoff, recording_parts
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.recording_coverage import Unclear, phone_clock_ahead, uncovered
from utils.encryption import decrypt_audio_chunk
from utils.executor_marks import no_provider_call
from utils.executors import run_blocking, submit_with_context, sync_executor
from utils.other import storage
from utils.other.private_sync_get_metrics import Reader, object_get_reader
from utils.other.raw_audio import wal_packets
from utils.other.raw_live_source import regional_objects
from utils.stt.local_vad import offline_pcm_speech_segments
from utils.sync.capture_receipt_telemetry import MARKER_ATTR
from utils.sync.stage import current_stage

logger = logging.getLogger(__name__)

MAX_BYTES = 4 * 1024 * 1024
MAX_SECONDS = 600
READ_SECONDS = 1.0  # all that the shadow may add to an answer
WORK_SECONDS = 20.0
EDGE_SECONDS = 10.0  # refused_speech.CLOCK_EDGE_SECONDS: nearer than this may only be clock error
GAP_SECONDS = 10.0
MAX_PACKS = 64
MAX_PACK_READS = 16
MAX_PACK_BYTES = 8 * 1024 * 1024

BRANCHES = ('session_mismatch', 'audio_coverage_unproven')
OUTCOMES = (
    # ``take`` would answer with a receipt: speech no finished unit has, only silence, or speech that units have by time,
    # split by whether the same bytes are stored.
    'would_receipt',
    'silent_only',
    'coverage_byte_match',
    'coverage_time_only_mismatch',
    'coverage_bytes_unknown',
    # ``take`` would refuse. ``ineligible``: it is never asked, or the file is not one supported WAL.
    'clock_untrusted',
    'boundary_ambiguous',
    'privacy_refused',
    'ineligible',
    # Not measured.
    'budget_skipped',
    'error',
)
GAPS = ('none', '10_30s', '30_120s', 'over_120s', 'unknown')
uploads = Counter(
    'omi_sync_part_custody_shadow_total',
    'Sampled refused late uploads by what parts custody would do with them; nothing is stored',
    ['branch', 'outcome'],
)
gaps = Counter(
    'omi_sync_part_custody_shadow_gap_total',
    'The same uploads by their longest speech that no finished unit has, over 10 s and outside the 10 s clock edge',
    ['branch', 'sca11216_gap'],
)
for _branch in BRANCHES:
    for _outcome in OUTCOMES:
        uploads.labels(_branch, _outcome)
    for _gap in GAPS:
        gaps.labels(_branch, _gap)
_slot = threading.BoundedSemaphore(1)
_ERASED = ('recording erased', 'unknown deleted interval')


class _Stop(Exception):
    """The outcome is known. ``args[0]`` is one of ``OUTCOMES``."""


class Sample:
    """One sampled upload: its bytes and this process's slot, or why it has none."""

    def __init__(self):
        self.name, self.raw, self.skipped = '', b'', None
        self._held = _slot.acquire(blocking=False)
        if not self._held:
            self.skipped = 'budget_skipped'

    async def read(self, name, reader):
        """``reader`` gives at most ``MAX_BYTES + 1`` bytes."""
        try:
            self.name, self.raw = name, await asyncio.wait_for(reader, READ_SECONDS)
            if len(self.raw) > MAX_BYTES:
                self.skip('budget_skipped')
        except TimeoutError:
            self.skip('budget_skipped')
        except Exception as error:
            self.skip('error')
            _note('read', error)
        except BaseException:
            self.drop()
            raise

    def skip(self, outcome):
        self.skipped = outcome
        self.drop()

    def drop(self, _=None):
        self.raw = b''
        if self._held:
            self._held = False
            _slot.release()

    def finish(self, response, *, uid, cid, sid, source, device, clock):
        """Count the refusal, if it is one of ours, and plan it detached. Never raises.

        Synchronous on purpose: with no await, a cancelled request cannot lose the slot between here and the callback.
        """
        branch = None
        try:
            marked = getattr(response, MARKER_ATTR, (None, None, None))[1]
            if getattr(response, 'status_code', None) != 409 or marked not in BRANCHES:
                return
            branch = marked
            outcome = _before_bytes(branch, response, sid, device, clock) or self.skipped
            if outcome:
                uploads.labels(branch, outcome).inc()
                return
            upload = dict(uid=uid, cid=cid, sid=sid, source=source, device=device, clock=clock)
            future = submit_with_context(sync_executor, _run, branch, self.name, self.raw, upload)
            self._held = False  # the callback owns the slot now, also when the pool drops the task
            future.add_done_callback(lambda _: _slot.release())
        except Exception as error:
            _note('start', error)
            if branch:
                uploads.labels(branch, 'error').inc()
        finally:
            self.drop()


def _note(step, error):
    logger.info('event=recording_part_shadow outcome=%s_failed exception_type=%s', step, type(error).__name__)


def _sampled() -> bool:
    percent = part_shadow_percent()
    return percent > 0 and random.random() * 100 < percent


def _before_bytes(branch, response, sid, device, clock):
    # Only a session that is bound to another conversation is offered to ``take``.
    bound = getattr(response, '_closed_rollover', ('skip_missing_binding',))[0] != 'skip_missing_binding'
    if not sid or not device or branch == 'session_mismatch' and not bound:
        return 'ineligible'
    ahead = phone_clock_ahead(clock)
    return 'clock_untrusted' if ahead is None or abs(ahead) > 1 else None


async def keep_staged(paths) -> Sample | None:
    """A sampled upload's bytes, before the route can remove its staged file."""
    if not _sampled():
        return None
    sample = Sample()
    if not paths or len(paths) != 1:
        sample.skip('ineligible')
    elif not sample.skipped:
        await sample.read(Path(paths[0]).name, run_blocking(sync_executor, _read, paths[0]))
    return sample


def _read(path) -> bytes:
    with open(path, 'rb') as file:
        return file.read(MAX_BYTES + 1)


async def observe_early(files, names, response, **upload) -> None:
    """A refusal given before staging: the bytes are still in the parsed request."""
    if not _sampled():
        return
    sample = Sample()
    try:
        if len(files) != 1:
            sample.skip('ineligible')
        elif not sample.skipped:
            await sample.read(os.path.basename(names[0]), files[0].read(MAX_BYTES + 1))
        sample.finish(response, **upload)
    finally:
        sample.drop()


@no_provider_call
def _run(branch, name, raw, upload):
    outcome, gap = 'error', None
    deadline = time.monotonic() + WORK_SECONDS
    try:
        with rpc_deadline.rpc_deadline(deadline):
            outcome, gap = _plan(name, raw, deadline, **upload)
    except _Stop as stop:
        outcome = stop.args[0]
    except (BatchPrivacyBlocked, recording_parts.CloudSyncOff, legal_holds.LegalHoldActive):
        outcome = 'privacy_refused'
    except legal_holds.DestructiveOperationInProgress:
        outcome = 'privacy_refused'
    except TimeoutError:
        outcome = 'budget_skipped'
    except Exception as error:
        _note('plan', error)
    uploads.labels(branch, outcome).inc()
    if gap is not None:
        gaps.labels(branch, gap).inc()


def _in_time(deadline):
    if time.monotonic() >= deadline:
        raise _Stop('budget_skipped')


def _plan(name, raw, deadline, *, uid, cid, sid, source, device, clock):
    try:
        frames = record_wal_handoff.recording_bytes_frames(name, raw, MAX_SECONDS)
    except ValueError:
        raise _Stop('ineligible') from None
    if frames is None:
        raise _Stop('budget_skipped')
    entry, body, offsets, phone_edges, decoded = frames
    ahead = phone_clock_ahead(clock)
    if ahead is None:
        raise _Stop('clock_untrusted')
    edges = [float(edge) - ahead for edge in phone_edges]
    if edges[-1] > clock[1] + 1:
        raise _Stop('clock_untrusted')
    store = FirestoreStore(f'batch_pipeline_{current_stage()}')
    rpc_deadline.bind_firestore_client(store.client)
    context = dict(start=edges[0], end=edges[-1], device=device, source=source, sid=sid)
    authority = _authority(store, uid, cid, context, deadline)
    _in_time(deadline)
    reply = go_session.recording_offer_shadow(
        uid, dict(edges=edges, windows=authority['windows'], deleted=authority['deleted'], trusted=True)
    )
    if reply.get('refused'):
        raise _Stop('privacy_refused' if reply['refused'] == 'privacy' else 'boundary_ambiguous')
    manifest, payloads = recording_parts.split(
        uid, 'shadow', (entry, body, offsets, edges, decoded), reply['cuts'], offline_pcm_speech_segments
    )
    del decoded, frames
    found = []
    for part in manifest:
        if 'path' in part:
            _in_time(deadline)
            stored, _, speech = payloads[part['id']]
            found.append(_coverage(store, uid, part, stored, speech, deadline))
    if not found:
        return 'silent_only', 'none'
    gap = max((each[1] for each in found), key=lambda length: float('inf') if length is None else length)
    states = {each[0] for each in found}
    for outcome in ('would_receipt', 'coverage_time_only_mismatch', 'coverage_bytes_unknown'):
        if outcome in states:
            return outcome, _bucket(gap)
    return 'coverage_byte_match', _bucket(gap)


def _authority(store, uid, cid, context, deadline):
    """``take``'s reads in one read-only snapshot. It also skips an account under a legal hold."""
    client = store.client

    def read(view):
        tx = view.transaction
        legal_holds.assert_legal_hold_inactive_transaction(tx, client, uid=uid)
        with legal_holds.external_write_fence(uid, firestore_client=client, transaction=tx):
            row = client.collection('users').document(uid).collection('conversations').document(cid)
            held = row.get(field_paths=['record_wal_handoff_present'], transaction=tx).to_dict() or {}
            if held.get('record_wal_handoff_present'):
                raise _Stop('ineligible')
            return recording_parts._authority(client, tx, uid, context)  # pyright: ignore[reportPrivateUsage]

    try:
        authority = store.run_read_only(read, deadline=deadline)
    except recording_parts._RecordingChanged as error:  # pyright: ignore[reportPrivateUsage]
        raise _Stop('privacy_refused' if error.args[0] in _ERASED else 'boundary_ambiguous') from None
    except (KeyError, AttributeError):  # a conversation or deletion without an end
        raise _Stop('boundary_ambiguous') from None
    if cid not in [window['id'] for window in authority['windows']]:
        raise _Stop('boundary_ambiguous')
    return authority


def _coverage(store, uid, part, stored, speech, deadline):
    """``(outcome, longest uncovered speech)`` of one part. The length is None when units cannot tell."""
    try:
        spans = recording_parts.held_spans(store, uid, part, deadline)
    except (Unclear, ArtifactReadLimit):
        spans = None
    if spans is None:
        return 'would_receipt', None
    near = [(left - EDGE_SECONDS, right + EDGE_SECONDS) for left, right in spans]
    longest = max(
        (
            right - left
            for span in speech
            for left, right in uncovered(part['start'] + span['start'], part['start'] + span['end'], near, minimum=0)
        ),
        default=0.0,
    )
    if uncovered(part['start'], part['end'], spans, minimum=0):
        return 'would_receipt', longest
    same = _same_bytes(uid, part, stored, deadline)
    if same is None:
        return 'coverage_bytes_unknown', longest
    return 'coverage_byte_match' if same else 'coverage_time_only_mismatch', longest


def _bucket(length):
    if length is None:
        return 'unknown'
    if length <= GAP_SECONDS:
        return 'none'
    return '10_30s' if length <= 30 else '30_120s' if length <= 120 else 'over_120s'


@object_get_reader(Reader.SYNC_RECOVERY)
def _same_bytes(uid, part, stored, deadline) -> bool | None:
    """Whether stored live Opus packs near this part hold every one of its packets. None: cannot tell."""
    cid, bucket = part['id'], storage.get_private_cloud_sync_bucket()
    rpc_deadline.bind_storage_client(getattr(bucket, 'client', None))
    wanted, known, size = {hashlib.sha256(packet).digest() for packet in wal_packets(stored)}, set(), 0
    try:
        packs = list(
            bucket.list_blobs(prefix=f'raw-live/{uid}/{cid}/', max_results=MAX_PACKS + 1, timeout=5, retry=None)
        )
        if len(packs) > MAX_PACKS:
            return None
        packs += [blob for _, blob, _ in regional_objects(bucket, uid, cid, deadline=deadline, limit=MAX_PACKS)]
        near = [
            blob
            for blob in packs
            if float(blob.metadata['capture_start']) < part['end']
            and float(blob.metadata['capture_end']) > part['start']
        ]
        if not near or len(near) > MAX_PACK_READS:
            return None
        for blob in near:
            size += blob.size
            if blob.metadata.get('codec') != 'opus' or size > MAX_PACK_BYTES:
                return None
            _in_time(deadline)
            raw = blob.download_as_bytes(if_generation_match=int(blob.generation), timeout=5, retry=None)
            if blob.metadata.get('encrypted') == 'true' or blob.name.endswith('.enc'):
                raw = decrypt_audio_chunk(raw, uid)[0]
            known.update(hashlib.sha256(packet).digest() for packet in wal_packets(raw))
    except (ValueError, KeyError, TypeError, TimeoutError, NotFound):
        return None
    return wanted <= known
