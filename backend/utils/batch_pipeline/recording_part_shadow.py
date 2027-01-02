"""Count what parts custody (``recording_parts.take``) would do with refused late uploads (SCA-11601). Temporary.

``SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT`` is the share of refusals sampled, and the kill switch: 1 by default, 0 is off.
For that share of ``session_mismatch`` and ``audio_coverage_unproven`` refusals it copies the upload's bytes into memory
and, after the answer is decided, runs the same ownership checks, cutter and coverage check as ``take``. It never changes the
answer and never writes a receipt, an object or a row. One upload at a time per process; anything over a limit is
dropped.

``take`` refuses every upload of several files. Those are also planned file by file, in counters of their own, to show
what custody would do if it took them.

Metrics carry only a branch, an outcome, a reason, one or many files, and a length bucket. Nothing here can raise into
the request.
"""

import asyncio
from contextlib import contextmanager
import hashlib
import logging
import math
import os
from pathlib import Path
import random
import threading
import time
from typing import Any

from google.api_core.exceptions import NotFound
from prometheus_client import Counter

from config.batch_pipeline_record_wal_handoff import part_shadow_percent
from database import legal_holds, rpc_deadline
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_store import FirestoreStore
from database.batch_privacy_attempt import batch_transaction_reads
from utils.batch_pipeline import go_session, record_wal_handoff, recording_parts
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.recording_coverage import Unclear, phone_clock_ahead, sound_spans, touching_units, uncovered
from utils.encryption import decrypt_audio_chunk
from utils.executor_marks import no_provider_call
from utils.executors import run_blocking, submit_with_context, sync_executor
from utils.other import storage
from utils.other.private_sync_get_metrics import Reader, object_get_reader
from utils.other.raw_audio import filename_provenance, wal_packets
from utils.other.raw_live_source import regional_objects
from utils.stt.local_vad import offline_pcm_speech_segments
from utils.sync.capture_receipt_telemetry import MARKER_ATTR
from utils.sync.stage import current_stage

logger = logging.getLogger(__name__)

# Every limit is for the whole upload, however many files it has.
MAX_BYTES = 4 * 1024 * 1024
MAX_SECONDS = 600
MAX_FILES = 20  # the app's own limit for one upload
MAX_AUTHORITY_READS = 8
READ_SECONDS = 1.0  # all that the shadow may add to an answer
WORK_SECONDS = 20.0
EDGE_SECONDS = 10.0  # refused_speech.CLOCK_EDGE_SECONDS: nearer than this may only be clock error
GAP_SECONDS = 10.0
MAX_PACKS = 64
MAX_PACK_READS = 16
MAX_PACK_BYTES = 8 * 1024 * 1024

BRANCHES = ('session_mismatch', 'audio_coverage_unproven')
# Every outcome with its reasons; '' has none. An upload of several files gets the first of these that one of its files
# has: one answer releases every file on the phone, so each of them must be safe.
REASONS = {
    # ``take`` would refuse.
    'privacy_refused': ('sync_off', 'sync_unset', 'legal_hold', 'deleted_overlap', 'merged_marker', 'other'),
    'clock_untrusted': ('missing', 'late_1_5s', 'late_over_5s', 'ahead', 'future_end'),
    # It is never asked, or the file is not one supported WAL.
    'ineligible': ('multi_file', 'no_session', 'no_device', 'unbound', 'wal_name', 'wal_format', 'handoff_held'),
    'boundary_ambiguous': ('',),
    # Not measured.
    'error': ('',),
    'budget_skipped': ('',),
    # ``take`` would answer with a receipt: speech no finished unit has, speech that units have by time, split by
    # whether the same bytes are stored, or only silence. ``take`` itself never compares bytes: that split exists in
    # this shadow alone and proves nothing to custody or retention.
    'would_receipt': ('',),
    'coverage_time_only_mismatch': ('',),
    'coverage_bytes_unknown': ('',),
    'coverage_byte_match': ('',),
    'silent_only': ('',),
}
OUTCOMES = tuple(REASONS)
RECEIPTS = OUTCOMES[OUTCOMES.index('would_receipt') :]
GAPS = ('none', '10_30s', '30_120s', 'over_120s', 'unknown')
uploads = Counter(
    'omi_sync_part_custody_shadow_total',
    'Sampled refused late uploads by what parts custody would do with them; nothing is stored',
    ['branch', 'outcome', 'reason'],
)
multi_uploads = Counter(
    'omi_sync_part_custody_shadow_multi_total',
    'The uploads counted as multi_file, by what custody would do if it took several files at once',
    ['branch', 'outcome', 'reason'],
)
multi_files = Counter(
    'omi_sync_part_custody_shadow_multi_files_total',
    'Each file of those uploads on its own',
    ['branch', 'outcome', 'reason'],
)
gaps = Counter(
    'omi_sync_part_custody_shadow_gap_total',
    'Uploads with a receipt by their longest speech that no finished unit has, over 10 s and outside the 10 s clock edge',
    ['branch', 'files', 'sca11216_gap'],
)
for _branch in BRANCHES:
    for _outcome, _reasons in REASONS.items():
        for _reason in _reasons:
            uploads.labels(_branch, _outcome, _reason)
            if _reason != 'multi_file':
                multi_uploads.labels(_branch, _outcome, _reason)
                multi_files.labels(_branch, _outcome, _reason)
    for _gap in GAPS:
        gaps.labels(_branch, 'one', _gap)
        gaps.labels(_branch, 'many', _gap)
_slot = threading.BoundedSemaphore(1)
_ACCOUNT_REFUSED = (
    BatchPrivacyReason.ACCOUNT_DELETED,
    BatchPrivacyReason.ACCOUNT_MISSING,
    BatchPrivacyReason.DATA_PROTECTION_CHANGED,
    BatchPrivacyReason.PRIVACY_GENERATION_CHANGED,
)


class _Stop(Exception):
    """The verdict is known: an outcome and its reason."""

    def __init__(self, outcome, reason=''):
        super().__init__(outcome, reason)
        self.verdict = outcome, reason


class _File:
    def __init__(self, name, raw):
        self.name, self.raw = name, raw
        self.verdict = None  # (outcome, reason) once known
        self.longest = 0.0  # its longest uncovered speech; infinite when units cannot tell
        self.frames, self.edges = None, []
        self.windows, self.deleted = [], []
        self.parts = []  # (part, stored bytes, speech) of each part with speech


class Sample:
    """One sampled upload: its bytes and this process's slot, or why it has none."""

    def __init__(self, count):
        self.count, self.files, self.skipped = count, [], None
        self._held = _slot.acquire(blocking=False)
        if not self._held or count > MAX_FILES:
            self.skip('budget_skipped')

    async def read(self, names, reader):
        """``reader`` gives the bytes of every file, and stops after ``MAX_BYTES + 1`` in all."""
        try:
            raws = await asyncio.wait_for(reader, READ_SECONDS)
            if sum(map(len, raws)) > MAX_BYTES:
                self.skip('budget_skipped')
            else:
                self.files = [_File(name, raw) for name, raw in zip(names, raws, strict=True)]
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
        self.files = []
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
            if self.count > 1:
                uploads.labels(branch, 'ineligible', 'multi_file').inc()
            verdict = _before_bytes(branch, response, sid, device, clock) or self.skipped and (self.skipped, '')
            if verdict:
                _count(branch, [verdict] * self.count)
                return
            upload = dict(uid=uid, cid=cid, sid=sid, source=source, device=device, clock=clock)
            future = submit_with_context(sync_executor, _run, branch, self.files, upload)
            self._held = False  # the callback owns the slot now, also when the pool drops the task
            future.add_done_callback(lambda _: _slot.release())
        except Exception as error:
            _note('start', error)
            if branch:
                _count(branch, [('error', '')] * self.count)
        finally:
            self.drop()


def _count(branch, verdicts, longest=0.0) -> None:
    """One upload, from the verdict of each file."""
    worst = min(verdicts, key=lambda verdict: OUTCOMES.index(verdict[0]))
    many = len(verdicts) > 1
    (multi_uploads if many else uploads).labels(branch, *worst).inc()
    if many:
        for verdict in verdicts:
            multi_files.labels(branch, *verdict).inc()
    if worst[0] in RECEIPTS:
        gaps.labels(branch, 'many' if many else 'one', _bucket(longest)).inc()


def _note(step, error):
    logger.info('event=recording_part_shadow outcome=%s_failed exception_type=%s', step, type(error).__name__)


def _sampled() -> bool:
    percent = part_shadow_percent()
    return percent > 0 and random.random() * 100 < percent


def _before_bytes(branch, response, sid, device, clock):
    if not sid:
        return 'ineligible', 'no_session'
    if not device:
        return 'ineligible', 'no_device'
    # Only a session that is bound to another conversation is offered to ``take``.
    bound = getattr(response, '_closed_rollover', ('skip_missing_binding',))[0] != 'skip_missing_binding'
    if branch == 'session_mismatch' and not bound:
        return 'ineligible', 'unbound'
    reason = _clock_reason(clock)
    return ('clock_untrusted', reason) if reason else None


def _clock_reason(clock) -> str | None:
    """Why ``take`` would not trust this clock. A slow connection also makes an upload late."""
    try:
        ahead = float(clock[0]) - clock[1]
    except (TypeError, ValueError):
        return 'missing'
    if not math.isfinite(ahead):
        return 'missing'
    if abs(ahead) <= 1:
        return None
    return 'ahead' if ahead > 0 else 'late_1_5s' if ahead >= -5 else 'late_over_5s'


async def keep_staged(paths) -> Sample | None:
    """A sampled upload's bytes, before the route can remove its staged files."""
    if not paths or not _sampled():
        return None
    sample = Sample(len(paths))
    if not sample.skipped:
        await sample.read([Path(path).name for path in paths], run_blocking(sync_executor, _read_staged, list(paths)))
    return sample


def _read_staged(paths) -> list[bytes]:
    raws, left = [], MAX_BYTES + 1
    for path in paths:
        with open(path, 'rb') as file:
            raws.append(file.read(left) if left else b'')
        left -= len(raws[-1])
    return raws


async def _read_request(files) -> list[bytes]:
    raws, left = [], MAX_BYTES + 1
    for file in files:
        raws.append(await file.read(left) if left else b'')
        left -= len(raws[-1])
    return raws


async def observe_early(files, names, response, **upload) -> None:
    """A refusal given before staging: the bytes are still in the parsed request."""
    if not files or not _sampled():
        return
    sample = Sample(len(files))
    try:
        if not sample.skipped:
            await sample.read([os.path.basename(name) for name in names], _read_request(files))
        sample.finish(response, **upload)
    finally:
        sample.drop()


@no_provider_call
def _run(branch, files, upload):
    deadline = time.monotonic() + WORK_SECONDS
    with _settling(files), rpc_deadline.rpc_deadline(deadline):
        _plan(files, deadline, **upload)
    verdicts = [file.verdict or ('error', '') for file in files]
    _count(branch, verdicts, max(file.longest for file in files))


@contextmanager
def _settling(files):
    """Whatever stops the block is the verdict of the files that have none yet."""
    try:
        yield
    except Exception as error:
        _settle(files, _verdict(error))


def _settle(files, verdict):
    for file in files:
        file.verdict = file.verdict or verdict


def _verdict(error) -> tuple[str, str]:
    if isinstance(error, _Stop):
        return error.verdict
    if isinstance(error, legal_holds.LegalHoldActive):
        return 'privacy_refused', 'legal_hold'
    if isinstance(error, BatchPrivacyBlocked):
        if error.account_sync_disabled:
            return 'privacy_refused', 'sync_off'
        deleted = error.reason is BatchPrivacyReason.CONVERSATION_DELETED
        return 'privacy_refused', 'deleted_overlap' if deleted else 'other'
    if isinstance(error, (recording_parts.CloudSyncOff, legal_holds.DestructiveOperationInProgress)):
        return 'privacy_refused', 'other'
    if isinstance(error, TimeoutError):
        return 'budget_skipped', ''
    _note('plan', error)
    return 'error', ''


def _in_time(deadline):
    if time.monotonic() >= deadline:
        raise _Stop('budget_skipped')


def _plan(files, deadline, *, uid, cid, sid, source, device, clock):
    def waiting():
        return [file for file in files if file.verdict is None]

    seconds = float(MAX_SECONDS)
    for file in files:
        with _settling([file]):
            _in_time(deadline)
            seconds -= _decode(file, seconds, clock)
    if not waiting():
        return
    store = FirestoreStore(f'batch_pipeline_{current_stage()}')
    rpc_deadline.bind_firestore_client(store.client)
    _authorize(store, uid, cid, waiting(), dict(device=device, source=source, sid=sid), deadline)
    for file in waiting():
        with _settling([file]):
            _in_time(deadline)
            _cut(uid, file)
        file.frames = None
    if not waiting():
        return
    # One snapshot for every part: the files of an upload mostly share a conversation, whose units are read once.
    units = store.run_read_only(lambda view: _units(view, uid, waiting()), deadline=deadline)
    manifests, packs = {}, _Packs(uid, deadline)
    for file in waiting():
        with _settling([file]):
            found = []
            for part, stored, speech in file.parts:
                _in_time(deadline)
                near = units[part['name']]
                found.append(_coverage(store, part, stored, speech, near, manifests, packs, deadline))
            file.longest = max(each[1] for each in found)
            file.verdict = min((each[0] for each in found), key=OUTCOMES.index), ''


def _decode(file, seconds, clock) -> float:
    """Decode one WAL of at most ``seconds`` and put it on the server's clock. Its length."""
    if filename_provenance(file.name)['format'] == 'as-captured-file-v1':
        raise _Stop('ineligible', 'wal_name')
    try:
        frames = record_wal_handoff.recording_bytes_frames(file.name, file.raw, seconds)
    except ValueError:
        raise _Stop('ineligible', 'wal_format') from None
    if frames is None:
        raise _Stop('budget_skipped')
    entry, body, offsets, phone_edges, decoded = frames
    ahead = phone_clock_ahead(clock)
    if ahead is None:
        raise _Stop('clock_untrusted', 'missing')
    file.edges = [float(edge) - ahead for edge in phone_edges]
    if file.edges[-1] > clock[1] + 1:
        raise _Stop('clock_untrusted', 'future_end')
    file.frames = entry, body, offsets, file.edges, decoded
    return file.edges[-1] - file.edges[0]


def _authorize(store, uid, cid, files, context, deadline):
    """``take``'s ownership reads for every file, in one read-only snapshot. Also skips an account under a legal hold.

    The files are first asked about together, as one recording from the first start to the last end: what passes there
    passes for each of them. Only a refusal is narrowed down, by halves.
    """
    client, left = store.client, MAX_AUTHORITY_READS

    def ask(tx, group):
        nonlocal left
        if not left:
            raise _Stop('budget_skipped')
        left -= 1
        _in_time(deadline)
        start, end = group[0].edges[0], max(file.edges[-1] for file in group)
        try:
            return recording_parts._authority(  # pyright: ignore[reportPrivateUsage]
                client, tx, uid, dict(context, start=start, end=end)
            )
        except recording_parts._RecordingChanged as error:  # pyright: ignore[reportPrivateUsage]
            if error.args[0] == 'recording erased':
                raise _Stop('privacy_refused', 'deleted_overlap') from None
            if error.args[0] == 'unknown deleted interval':
                raise _Stop('privacy_refused', 'merged_marker') from None
            raise _Stop('boundary_ambiguous') from None
        except (KeyError, AttributeError):  # a conversation or deletion without an end
            raise _Stop('boundary_ambiguous') from None

    def resolve(tx, group):
        try:
            authority: dict[str, Any] = ask(tx, group)
        except recording_parts.CloudSyncOff:
            _settle(files, ('privacy_refused', _sync_reason(client, tx, uid)))
            return
        except (_Stop, BatchPrivacyBlocked) as error:
            verdict = _verdict(error)
            if isinstance(error, BatchPrivacyBlocked) and (
                error.account_sync_disabled or error.reason in _ACCOUNT_REFUSED
            ):
                _settle(files, verdict)
            elif len(group) == 1 or verdict[0] == 'budget_skipped':
                _settle(group, verdict)
            else:
                narrow(tx, group, verdict)
            return
        for file in group:
            file.windows = [w for w in authority['windows'] if w['start'] < file.edges[-1] and w['end'] > file.edges[0]]
            file.deleted = authority['deleted']
            if cid not in [window['id'] for window in file.windows]:
                file.verdict = 'boundary_ambiguous', ''

    def narrow(tx, group, verdict):
        if verdict[1] == 'merged_marker':
            # The latest file sees the fewest deletions. What it still sees refuses the earlier files too.
            *group, last = group
            resolve(tx, [last])
            if last.verdict == verdict:
                _settle(group, verdict)
        middle = (len(group) + 1) // 2
        for half in (group[:middle], group[middle:]):
            if half and half[0].verdict is None:
                resolve(tx, half)

    def read(view):
        tx = view.transaction
        legal_holds.assert_legal_hold_inactive_transaction(tx, client, uid=uid)
        with (
            legal_holds.external_write_fence(uid, firestore_client=client, transaction=tx),
            batch_transaction_reads(client, tx),
        ):
            row = client.collection('users').document(uid).collection('conversations').document(cid)
            held = row.get(field_paths=['record_wal_handoff_present'], transaction=tx).to_dict() or {}
            if held.get('record_wal_handoff_present'):
                raise _Stop('ineligible', 'handoff_held')
            resolve(tx, sorted(files, key=lambda file: file.edges[0]))

    store.run_read_only(read, deadline=deadline)


def _sync_reason(client, tx, uid) -> str:
    """``take`` also refuses an account that never chose, which the rest of the backend counts as on."""
    user = client.collection('users').document(uid).get(transaction=tx).to_dict() or {}
    setting = user.get('private_cloud_sync_enabled')
    return 'sync_unset' if setting is None else 'other' if setting is True else 'sync_off'


def _cut(uid, file):
    reply = go_session.recording_offer_shadow(
        uid, dict(edges=file.edges, windows=file.windows, deleted=file.deleted, trusted=True)
    )
    if reply.get('refused') == 'privacy':
        raise _Stop('privacy_refused', 'other')
    if reply.get('refused'):
        raise _Stop('boundary_ambiguous')
    # The handle only has to tell the files of this upload apart.
    manifest, payloads = recording_parts.split(
        uid, f'shadow-{id(file)}', file.frames, reply['cuts'], offline_pcm_speech_segments
    )
    for part in manifest:
        if 'path' in part:
            stored, _, speech = payloads[part['id']]
            file.parts.append((part, stored, speech))
    if not file.parts:
        raise _Stop('silent_only')


def _units(view, uid, files) -> dict:
    """The finished units near each part. None: they cannot say which time is covered."""
    found = {}
    for file in files:
        for part, _, _ in file.parts:
            try:
                found[part['name']] = touching_units(view, uid, part['id'], part['start'], part['end'])
            except Unclear:
                found[part['name']] = None
    return found


def _coverage(store, part, stored, speech, units, manifests, packs, deadline):
    """``(outcome, longest uncovered speech)`` of one part. The length is infinite when units cannot tell."""
    try:
        spans = None if units is None else sound_spans(store, units, deadline, manifests)
    except (Unclear, ArtifactReadLimit):
        spans = None
    if spans is None:
        return 'would_receipt', math.inf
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
    same = packs.hold(part, stored)
    if same is None:
        return 'coverage_bytes_unknown', longest
    return 'coverage_byte_match' if same else 'coverage_time_only_mismatch', longest


def _bucket(length):
    if length == math.inf:
        return 'unknown'
    if length <= GAP_SECONDS:
        return 'none'
    return '10_30s' if length <= 30 else '30_120s' if length <= 120 else 'over_120s'


class _Packs:
    """The stored live Opus packs near an upload. Each is listed and read once, within one limit for the upload."""

    def __init__(self, uid, deadline):
        self.uid, self.deadline = uid, deadline
        self.listed, self.packets = {}, {}
        self.reads = self.size = 0

    @object_get_reader(Reader.SYNC_RECOVERY)
    def hold(self, part, stored) -> bool | None:
        """Whether the packs near this part hold every one of its packets. None: cannot tell."""
        try:
            near = [
                blob
                for blob in self._list(part['id'])
                if float(blob.metadata['capture_start']) < part['end']
                and float(blob.metadata['capture_end']) > part['start']
            ]
            fresh = [blob for blob in near if (blob.name, blob.generation) not in self.packets]
            if not near or self.reads + len(fresh) > MAX_PACK_READS:
                return None
            known = set().union(*map(self._read, near))
        except (ValueError, KeyError, TypeError, TimeoutError, NotFound):
            return None
        return {hashlib.sha256(packet).digest() for packet in wal_packets(stored)} <= known

    def _list(self, cid):
        if cid not in self.listed:
            self.listed[cid] = []  # a listing that fails is not tried again
            bucket = storage.get_private_cloud_sync_bucket()
            rpc_deadline.bind_storage_client(getattr(bucket, 'client', None))
            prefix = f'raw-live/{self.uid}/{cid}/'
            packs = list(bucket.list_blobs(prefix=prefix, max_results=MAX_PACKS + 1, timeout=5, retry=None))
            if len(packs) > MAX_PACKS:
                raise ValueError('too many packs')
            regional = regional_objects(bucket, self.uid, cid, deadline=self.deadline, limit=MAX_PACKS)
            self.listed[cid] = packs + [blob for _, blob, _ in regional]
        return self.listed[cid]

    def _read(self, blob) -> set[bytes]:
        key = blob.name, blob.generation
        if key not in self.packets:
            self.reads += 1
            self.size += blob.size
            if blob.metadata.get('codec') != 'opus' or self.size > MAX_PACK_BYTES:
                raise ValueError('unsupported pack or too large')
            _in_time(self.deadline)
            raw = blob.download_as_bytes(if_generation_match=int(blob.generation), timeout=5, retry=None)
            if blob.metadata.get('encrypted') == 'true' or blob.name.endswith('.enc'):
                raw = decrypt_audio_chunk(raw, self.uid)[0]
            self.packets[key] = {hashlib.sha256(packet).digest() for packet in wal_packets(raw)}
        return self.packets[key]
