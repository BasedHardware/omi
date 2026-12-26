"""Count speech in refused late uploads that no conversation of the recording covers (SCA-9435). Temporary.

Runs detached, after the route has decided its 409, on short-lived hard links to the staged files. It never changes
the answer, stores or sends audio, or starts transcription: units are compared by time only, and speech is found
by the local CPU detector. Estimate phone skew at request arrival and count remaining edge uncertainty separately.
One file runs at a time per process. Busy, unclear or failed files are skipped.

Accounts pinned to Go are sampled by account and counted apart, in the ``go_`` counters, with a reason for each skip.
Refusals because the server could not match the audio (``audio_coverage_unproven``) have the ``unproven_`` counters.
Metrics and logs carry only totals over many files. Nothing here can raise into the request.
"""

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import threading
import time

from prometheus_client import Counter

from config.batch_pipeline_refused_speech import (
    MAX_DOCUMENT_READS,
    go_account_selected,
    go_refused_speech_selected,
    refused_speech_dir,
    refused_speech_selected,
)
from config.record_audio import record_identity
from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from database import users as users_db
from database.batch_pipeline_privacy import read_batch_owner_snapshot
from database.record_wal_duplicate import AuthorityReads, PointReads
from database.sync_record_wait_cache import claim_refused_speech_marker, refused_speech_accounts
from database.sync_recording_lineage import get_recording_generations
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
from utils.batch_pipeline.record_gap_fill import RATE, source_units, wav_pcm
from utils.batch_pipeline.record_wal_sample import staged_provenance
from utils.executor_marks import no_provider_call
from utils.executors import submit_with_context, sync_executor
from utils.other.audio_opus import opus_packet_samples
from utils.other.raw_audio import wal_packets
from utils.stt.local_vad import offline_pcm_speech_segments
from utils.subscription import is_paid_plan
from utils.sync.capture_receipt_telemetry import MARKER_ATTR

logger = logging.getLogger(__name__)

MAX_BYTES = 8 * 1024 * 1024
MAX_GENERATIONS = 8
MAX_AUDIO_SECONDS = 1200  # decoded audio held in memory
DEADLINE_SECONDS = 60.0
# A shorter hole is a unit boundary, not evidence of missing audio.
MIN_GAP_SECONDS = 2.0
# Uncovered time this close to covered time may only be clock error. Of 18,555 recordings that also sent a file
# within two minutes of capture (2026-12-21 and 22), 59 showed a phone more than 10 seconds ahead.
CLOCK_EDGE_SECONDS = 10.0
NEW_AUDIO_SECONDS = 25 * 3600

seconds = Counter(
    'omi_record_wal_handoff_refused_speech_seconds_total',
    'Sampled refused uploads: covered audio, and uncovered speech and non-speech; edge_* may be clock error',
    ['plan', 'age', 'kind'],
)
files = Counter(
    'omi_record_wal_handoff_refused_speech_files_total', 'Sampled refused uploads by measurement outcome', ['outcome']
)
cpu = Counter('omi_record_wal_handoff_refused_speech_cpu_seconds_total', 'Thread CPU spent on the measurement')
for _outcome in ('measured', 'repeat', 'daily_limit', 'busy', 'too_large', 'many_units', 'unclear', 'failed'):
    files.labels(_outcome)
go_seconds = Counter(
    'omi_record_wal_handoff_refused_speech_go_seconds_total',
    'The same seconds for sampled accounts pinned to Go, by whether the phone id is the same or changed',
    ['phone_id', 'plan', 'age', 'kind'],
)
go_files = Counter(
    'omi_record_wal_handoff_refused_speech_go_files_total',
    'Sampled refused uploads of accounts pinned to Go, by measurement outcome',
    ['phone_id', 'outcome'],
)
go_refusals = Counter(
    'omi_record_wal_handoff_refused_speech_go_refusals_total',
    'Every late refusal of the sampled accounts pinned to Go, retries included, by which engine holds the recording',
    ['branch', 'held_by'],
)
unproven_seconds = Counter(
    'omi_record_wal_handoff_refused_speech_unproven_seconds_total',
    'The same seconds for sampled late uploads refused because the server could not match their audio',
    ['plan', 'age', 'kind'],
)
unproven_files = Counter(
    'omi_record_wal_handoff_refused_speech_unproven_files_total',
    'Sampled late uploads refused because the server could not match their audio, by measurement outcome',
    ['outcome'],
)

UNPROVEN = 'unproven'
_slot = threading.BoundedSemaphore(1)


class _Unclear(Exception):
    """The record cannot say which time is covered, or its owner removed or restricted it. ``args`` may say which."""


def _report(go, outcome, *, uid='', plan=None, age=None, kinds=()) -> None:
    """Count one file. ``go`` is None for an account not pinned to Go, else ``same`` or ``changed`` for its phone id.
    It is ``UNPROVEN`` for any account when the audio, not the session or phone, could not be matched.

    Never raises: a count that fails is lost.
    """
    try:
        if go is None:
            files.labels(outcome).inc()
            for kind, value in kinds:
                seconds.labels(plan, age, kind).inc(value)
            return
        if go == UNPROVEN:
            unproven_files.labels(outcome).inc()
            for kind, value in kinds:
                unproven_seconds.labels(plan, age, kind).inc(value)
            return
        go_files.labels(go, outcome).inc()
        for kind, value in kinds:
            go_seconds.labels(go, plan, age, kind).inc(value)
        if not kinds:
            return
        found = dict(kinds)
        group = refused_speech_accounts(uid, go, sum(found.values()), found['speech'] + found['edge_speech'])
        if group:
            event = {'event': 'refused_speech_go_totals', 'severity': 'INFO', 'phone_id': go}
            event.update((key, round(value, 5)) for key, value in group.items())
            # A bare JSON line reaches Cloud Logging as jsonPayload. Totals over the group: nothing about this file.
            sys.stdout.write(json.dumps(event, separators=(',', ':'), sort_keys=True) + '\n')
            sys.stdout.flush()
    except Exception as error:
        _note('report', error)


def _note(step, error) -> None:
    try:
        logger.info('event=refused_speech outcome=%s_failed exception_type=%s', step, type(error).__name__)
    except Exception:
        pass


def count_refusal(uid, response) -> None:
    """One late refusal of a sampled account pinned to Go, so the share this module cannot measure is known."""
    try:
        if getattr(response, 'status_code', None) == 409 and go_account_selected(uid):
            _, branch, _ = getattr(response, MARKER_ATTR, (None, None, None))
            branch = branch if branch in ('session_mismatch', 'owner_context_mismatch') else 'other'
            go_refusals.labels(branch, 'go' if getattr(response, 'go_held', False) else 'python').inc()
    except Exception as error:
        _note('refusal', error)


def uncovered(start: float, end: float, spans, *, minimum: float = MIN_GAP_SECONDS) -> list[tuple[float, float]]:
    """Holes of at least ``minimum`` seconds left in [start, end) by ``spans``."""
    holes, cursor = [], start
    for left, right in [*sorted(spans), (end, end)]:
        left = min(left, end)
        if left > cursor and left - cursor >= minimum:
            holes.append((cursor, left))
        cursor = max(cursor, right)
    return holes


def _overlap(start, end, spans) -> float:
    return sum(max(0.0, min(end, right) - max(start, left)) for left, right in spans)


def _staged_seconds(path) -> float:
    """Duration from packet headers, before anything is decoded."""
    info = staged_provenance(path, normalize_names=True)
    packets = wal_packets(Path(path).read_bytes())
    if info.get('codec') == 'pcm16':
        samples = sum(len(packet) // 2 for packet in packets)
    elif info.get('codec') == 'opus':
        samples = sum(opus_packet_samples(packet, info['sample_rate']) for packet in packets)
    else:
        raise _Unclear
    return samples / info['sample_rate']


def _plan_class(uid, now) -> str:
    subscription = users_db.get_user_subscription(uid, read_only=True)
    promo = users_db.normalize_subscription_promo(users_db.get_user_subscription_promo(uid))
    if (subscription.trial_end or 0) > now or promo and promo['expires_at'] > now:
        return 'trial_promo'
    return 'paid' if is_paid_plan(subscription.plan) else 'free'


def _covered_spans(store, uid, sid, cid, source, device, start, end, go=None) -> list[tuple[float, float]]:
    """Time held by finished units of every conversation of this recording. Reads metadata only."""
    if not sid:
        raise _Unclear('no_recording')
    rows = get_recording_generations(
        uid,
        sid,
        started_before=datetime.fromtimestamp(end, timezone.utc),
        finished_after=datetime.fromtimestamp(start, timezone.utc),
        limit=MAX_GENERATIONS,
        firestore_client=store.client,
    )
    if len(rows) > MAX_GENERATIONS:
        raise _Unclear('many_conversations')
    overlapping = {row['id'] for row in rows}
    keys = {cid, *overlapping}

    def read(tx):
        # Charge at least one read for the lineage query and reserve two for _plan_class.
        # Privacy (including redirects), intakes and jobs share the remaining point reads.
        remaining = MAX_DOCUMENT_READS - max(1, len(rows)) - 2
        tx.read_budget = PointReads(tx.read_budget, limit=remaining)
        snapshots = {}
        read_batch_owner_snapshot(
            tx.client,
            tx.transaction,
            uid,
            conversation_ids=keys,
            expected_generation=None,
            snapshots=snapshots,
            read_budget=AuthorityReads(tx.read_budget, limit=remaining),
        )
        spans = []
        for key in keys:
            row = snapshots['conversations'][key]
            if (
                (row.get('external_data') or {}).get('recording_origin_id') != sid
                or row.get('private_cloud_sync_enabled') is not True
                or row.get('source') != source
                or row.get('client_device_id') != device
                or any(row.get(k) for k in ('deleted', 'discarded', 'is_locked', 'sync_merged_into'))
            ):
                raise _Unclear('restricted')
            content = record_identity(uid, key)[0]
            # Go does not say which audio of a recording it holds has failed, so its time proves nothing here.
            if go and tx.get('content', f'{uid}/{content}').get('engine') == 'go':
                raise _Unclear('go_held')
            segments = tx.get('intakes', 'bp_' + content).get('segment_ids', [])
            # An overlapping conversation without native units is transcribed elsewhere, not missing.
            if key in overlapping and not segments:
                raise _Unclear('no_units')
            for job in (tx.get('jobs', segment) for segment in segments):
                left = job.get('capture_at')
                length = job.get('duration_seconds')
                if left is None or length is None:
                    raise _Unclear('no_units')
                if left < end and left + length > start:
                    if job.get('state') != 'committed':
                        raise _Unclear('unfinished')
                    spans.append((left, left + length))
        return spans

    return store.run_read_only(read)


def measure(store, uid, sid, cid, source, device, content_id, offset, go, paths) -> str:
    claimed = claim_refused_speech_marker(content_id)
    if not claimed:
        return 'daily_limit' if claimed is None else 'repeat'
    deadline = time.monotonic() + DEADLINE_SECONDS
    planned = 0.0
    for path in paths:
        planned += _staged_seconds(path)
        if planned > MAX_AUDIO_SECONDS:
            return 'too_large'
    audio = [(unit.capture_at - offset, wav_pcm(unit.wav)) for unit in source_units(paths)]
    if not audio:
        raise _Unclear
    total = sum(len(pcm) / 2 / RATE for _, pcm in audio)
    end = max(at + len(pcm) / 2 / RATE for at, pcm in audio)
    spans = _covered_spans(store, uid, sid, cid, source, device, min(at for at, _ in audio), end, go)
    near = [(left - CLOCK_EDGE_SECONDS, right + CLOCK_EDGE_SECONDS) for left, right in spans]
    speech = missing = edge_speech = edge = 0.0
    for at, pcm in audio:
        for left, right in uncovered(at, at + len(pcm) / 2 / RATE, spans):
            if time.monotonic() > deadline:
                return 'too_large'
            piece = pcm[round((left - at) * RATE) * 2 : round((right - at) * RATE) * 2]
            certain = uncovered(left, right, near, minimum=0.0)
            missing += right - left
            edge += right - left - _overlap(left, right, certain)
            for span in offline_pcm_speech_segments(piece):
                speech += span['duration']
                edge_speech += span['duration'] - _overlap(left + span['start'], left + span['end'], certain)
    now = time.time()
    plan, age = _plan_class(uid, now), 'new' if now - end <= NEW_AUDIO_SECONDS else 'older'
    kinds = (
        ('covered', total - missing),
        ('speech', speech - edge_speech),
        ('non_speech', missing - speech - edge + edge_speech),
        ('edge_speech', edge_speech),
        ('edge_non_speech', edge - edge_speech),
    )
    kinds = tuple((kind, max(0.0, value)) for kind, value in kinds)
    _report(go, 'measured', uid=uid, plan=plan, age=age, kinds=kinds)
    return 'measured'


@no_provider_call
def _run(*args) -> None:
    started = time.thread_time()
    outcome, go = 'failed', args[-2]
    try:
        outcome = measure(*args)
    except _Unclear as error:
        outcome = 'unclear' if go is None else f"unclear_{error.args[0] if error.args else 'audio'}"
    except ArtifactReadLimit:
        outcome = 'many_units'
    except Exception as error:
        _note('measure', error)
    finally:
        if outcome != 'measured':
            _report(go, outcome)
        cpu.inc(time.thread_time() - started)


class _Links:
    """This process's slot, with links to one upload's staged files. ``skipped`` says why there are none.

    A killed process leaves its links to die with its container's disk; if they survive, the next upload removes them.
    Links that cannot be made skip the file; nothing is copied.
    """

    def __init__(self, paths):
        self._directory = refused_speech_dir(os.getpid())
        self.skipped, self.paths, self.taken = 'busy', [], False
        self._held = _slot.acquire(blocking=False)
        if not self._held:
            return
        try:
            self.skipped = 'too_large' if sum(os.path.getsize(path) for path in paths) > MAX_BYTES else None
            if self.skipped:
                self.release()
                return
            self._directory.mkdir(parents=True)
            self.paths = [str(self._directory / Path(path).name) for path in paths]
            for path, link in zip(paths, self.paths):
                os.link(path, link)
        except Exception as error:
            self.skipped = 'failed'
            self.release()
            _note('start', error)

    def release(self, _=None) -> None:
        if self._held:
            self._held = False
            shutil.rmtree(self._directory, ignore_errors=True)
            _slot.release()

    def drop(self) -> None:
        """Release them unless a measurement took them over."""
        if not self.taken:
            self.release()


def keep(content_id, paths) -> _Links | None:
    """Links to a sampled upload before the coverage check, which removes the staged files. Never raises.

    Synchronous like ``_launch``. The caller must ``drop`` them on every way out.
    """
    try:
        return _Links(paths) if refused_speech_selected(content_id) else None
    except Exception as error:
        _note('keep', error)
        return None


def launch(**upload) -> None:
    """Measure one refused upload, or not. Never raises: the phone's answer is already decided."""
    try:
        _launch(**upload)
    except Exception as error:
        _note('launch', error)


def _launch(*, store, uid, sid, cid, source, device, content_id, clock, paths=(), go=None, links=None) -> None:
    """Link one sampled upload, unless ``links`` were kept, and measure it detached.

    Synchronous on purpose: with no await, a cancelled request cannot stop between taking the slot and handing the
    files over. The future's callback then owns cleanup, and it also runs when the pool drops the task at shutdown.
    ``go`` is described in ``_report``.
    """
    by_account = go is not None and go != UNPROVEN
    selected = go_refused_speech_selected(uid, content_id) if by_account else refused_speech_selected(content_id)
    if not selected or not device:
        return
    # Late file ends predate receipt even on fast phones. Use the app's send timestamp
    # against server arrival, never worker time. WAL names have whole-second precision.
    try:
        offset = float(clock[0]) - clock[1] if clock else None
    except (ValueError, TypeError):
        offset = None
    if offset is None or not abs(offset) <= CLOCK_SKEW_SECONDS:
        _report(go, 'unclear' if go is None else 'unclear_clock')
        return
    links = links or _Links(paths)
    if links.skipped:
        _report(go, links.skipped)
        return
    try:
        future = submit_with_context(
            sync_executor, _run, store, uid, sid, cid, source, device, content_id, round(offset), go, links.paths
        )
    except Exception as error:
        links.release()
        _report(go, 'failed')
        _note('start', error)
        return
    links.taken = True
    future.add_done_callback(links.release)
