"""Count speech in refused late uploads that no conversation of the recording covers (SCA-9435). Temporary.

Runs detached, after the route has decided its 409, on short-lived hard links to the staged files. It never changes
the answer, stores or sends audio, or starts transcription: units are compared by time only, and speech is found
by the local CPU detector. A late upload cannot reveal its phone's clock error, so uncovered time close to covered
time is counted apart, as edge_*. One file runs at a time per process; busy, unclear or failed files are skipped.
"""

from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import shutil
import threading
import time

from prometheus_client import Counter

from config.batch_pipeline_refused_speech import refused_speech_dir, refused_speech_selected
from config.record_audio import record_identity
from database import users as users_db
from database.sync_record_wait_cache import claim_refused_speech_marker
from database.sync_recording_lineage import get_recording_generations
from utils.batch_pipeline.record_gap_fill import RATE, source_units, wav_pcm
from utils.batch_pipeline.record_wal_sample import staged_provenance
from utils.executor_marks import no_provider_call
from utils.executors import submit_with_context, sync_executor
from utils.other.audio_opus import opus_packet_samples
from utils.other.raw_audio import wal_packets
from utils.stt.local_vad import offline_pcm_speech_segments
from utils.subscription import is_paid_plan

logger = logging.getLogger(__name__)

MAX_BYTES = 8 * 1024 * 1024
MAX_GENERATIONS = 8
MAX_UNITS = 64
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
for _outcome in ('measured', 'repeat', 'busy', 'too_large', 'unclear', 'failed'):
    files.labels(_outcome)

_slot = threading.BoundedSemaphore(1)


class _Unclear(Exception):
    """The record cannot say which time is covered, or its owner removed or restricted it."""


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


def _covered_spans(store, uid, sid, cid, source, device, start, end) -> list[tuple[float, float]]:
    """Time held by finished units of every conversation of this recording. Reads metadata only."""
    target = (
        store.client.collection('users').document(uid).collection('conversations').document(cid).get().to_dict() or {}
    )
    rows = get_recording_generations(
        uid,
        sid,
        started_before=datetime.fromtimestamp(end, timezone.utc),
        finished_after=datetime.fromtimestamp(start, timezone.utc),
        limit=MAX_GENERATIONS,
        firestore_client=store.client,
    )
    if (
        len(rows) > MAX_GENERATIONS
        or (target.get('external_data') or {}).get('recording_origin_id') != sid
        or target.get('private_cloud_sync_enabled') is not True
        or any(
            row.get('source') != source
            or row.get('client_device_id') != device
            or any(row.get(key) for key in ('deleted', 'discarded', 'is_locked', 'sync_merged_into'))
            for row in (target, *rows)
        )
    ):
        raise _Unclear
    overlapping = {row['id'] for row in rows}

    def read(tx):
        tx.check_privacy(uid, tuple({cid, *overlapping}))
        spans, reads = [], 0
        for key in {cid, *overlapping}:
            segments = tx.get('intakes', 'bp_' + record_identity(uid, key)[0]).get('segment_ids', [])
            reads += len(segments)
            # An overlapping conversation without native units is transcribed elsewhere, not missing.
            if reads > MAX_UNITS or key in overlapping and not segments:
                raise _Unclear
            for job in (tx.get('jobs', segment) for segment in segments):
                left = job.get('capture_at')
                length = job.get('duration_seconds')
                if left is None or length is None:
                    raise _Unclear
                if left < end and left + length > start:
                    if job.get('state') != 'committed':
                        raise _Unclear
                    spans.append((left, left + length))
        return spans

    return store.run_read_only(read)


def measure(store, uid, sid, cid, source, device, content_id, paths) -> str:
    if not claim_refused_speech_marker(content_id):
        return 'repeat'
    deadline = time.monotonic() + DEADLINE_SECONDS
    planned = 0.0
    for path in paths:
        planned += _staged_seconds(path)
        if planned > MAX_AUDIO_SECONDS:
            return 'too_large'
    audio = [(unit.capture_at, wav_pcm(unit.wav)) for unit in source_units(paths)]
    if not audio:
        raise _Unclear
    total = sum(len(pcm) / 2 / RATE for _, pcm in audio)
    end = max(at + len(pcm) / 2 / RATE for at, pcm in audio)
    spans = _covered_spans(store, uid, sid, cid, source, device, min(at for at, _ in audio), end)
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
    labels = _plan_class(uid, now), 'new' if now - end <= NEW_AUDIO_SECONDS else 'older'
    for kind, value in (
        ('covered', total - missing),
        ('speech', speech - edge_speech),
        ('non_speech', missing - speech - edge + edge_speech),
        ('edge_speech', edge_speech),
        ('edge_non_speech', edge - edge_speech),
    ):
        seconds.labels(*labels, kind).inc(max(0.0, value))
    return 'measured'


@no_provider_call
def _run(*args) -> None:
    started = time.thread_time()
    outcome = 'failed'
    try:
        outcome = measure(*args)
    except _Unclear:
        outcome = 'unclear'
    except Exception as error:
        logger.info('event=refused_speech outcome=failed exception_type=%s', type(error).__name__)
    finally:
        files.labels(outcome).inc()
        cpu.inc(time.thread_time() - started)


def launch(*, store, uid, sid, cid, source, device, content_id, paths) -> None:
    """Link one sampled upload and measure it detached. Never raises.

    Synchronous on purpose: with no await, a cancelled request cannot stop between taking the slot and handing the
    files over. The future's callback then owns cleanup, and it also runs when the pool drops the task at shutdown.
    ``backend_server`` removes the links of a killed worker. Links that cannot be made skip the file; nothing is copied.
    """
    if not refused_speech_selected(content_id) or not device:
        return
    if not _slot.acquire(blocking=False):
        files.labels('busy').inc()
        return
    directory = refused_speech_dir(os.getpid())

    def finish(_=None):
        shutil.rmtree(directory, ignore_errors=True)
        _slot.release()

    try:
        if sum(os.path.getsize(path) for path in paths) > MAX_BYTES:
            files.labels('too_large').inc()
            finish()
            return
        directory.mkdir(parents=True)
        links = [str(directory / Path(path).name) for path in paths]
        for path, link in zip(paths, links):
            os.link(path, link)
        future = submit_with_context(sync_executor, _run, store, uid, sid, cid, source, device, content_id, links)
    except Exception as error:
        finish()
        files.labels('failed').inc()
        logger.info('event=refused_speech outcome=not_started exception_type=%s', type(error).__name__)
        return
    future.add_done_callback(finish)
