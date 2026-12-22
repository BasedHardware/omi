"""Count speech in refused late uploads that no conversation of the recording covers (SCA-9435). Temporary.

Runs detached, after the route has decided its 409, on a short-lived copy of the staged files. It never changes
the answer, stores or sends audio, or starts transcription: units are compared by time only, and speech is found
by the local CPU detector. One file runs at a time per process; busy, unclear or failed files are skipped.
"""

from datetime import datetime, timezone
import logging
from pathlib import Path
import shutil
import tempfile
import threading
import time

from prometheus_client import Counter

from config.batch_pipeline_refused_speech import refused_speech_selected
from config.record_audio import record_identity
from database import users as users_db
from database.sync_record_wait_cache import claim_refused_speech_marker
from database.sync_recording_lineage import get_recording_generations
from utils.batch_pipeline.record_gap_fill import RATE, source_units, wav_pcm
from utils.executor_marks import no_provider_call
from utils.executors import run_blocking, submit_with_context, sync_executor
from utils.stt.local_vad import offline_pcm_speech_segments
from utils.subscription import is_paid_plan

logger = logging.getLogger(__name__)

MAX_BYTES = 8 * 1024 * 1024
MAX_GENERATIONS = 8
MAX_UNITS = 64
MAX_AUDIO_SECONDS = 1200  # decoded audio held in memory
DEADLINE_SECONDS = 60.0
# Phone and server clocks differ slightly; a shorter hole is not evidence of missing audio.
MIN_GAP_SECONDS = 2.0
NEW_AUDIO_SECONDS = 25 * 3600

seconds = Counter(
    'omi_record_wal_handoff_refused_speech_seconds_total',
    'Sampled refused uploads: audio covered by a finished unit, or uncovered speech and non-speech',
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


def uncovered(start: float, end: float, spans) -> list[tuple[float, float]]:
    """Holes of at least ``MIN_GAP_SECONDS`` left in [start, end) by ``spans``."""
    holes, cursor = [], start
    for left, right in [*sorted(spans), (end, end)]:
        left = min(left, end)
        if left - cursor >= MIN_GAP_SECONDS:
            holes.append((cursor, left))
        cursor = max(cursor, right)
    return holes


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
    audio, total = [], 0.0
    for unit in source_units(paths):
        audio.append((unit.capture_at, wav_pcm(unit.wav)))
        total += len(audio[-1][1]) / 2 / RATE
        if total > MAX_AUDIO_SECONDS:
            return 'too_large'
    if not audio:
        raise _Unclear
    end = max(at + len(pcm) / 2 / RATE for at, pcm in audio)
    spans = _covered_spans(store, uid, sid, cid, source, device, min(at for at, _ in audio), end)
    speech = missing = 0.0
    for at, pcm in audio:
        for left, right in uncovered(at, at + len(pcm) / 2 / RATE, spans):
            if time.monotonic() > deadline:
                return 'too_large'
            piece = pcm[round((left - at) * RATE) * 2 : round((right - at) * RATE) * 2]
            missing += len(piece) / 2 / RATE
            speech += sum(span['duration'] for span in offline_pcm_speech_segments(piece))
    now = time.time()
    labels = _plan_class(uid, now), 'new' if now - end <= NEW_AUDIO_SECONDS else 'older'
    for kind, value in (('covered', total - missing), ('speech', speech), ('non_speech', missing - speech)):
        seconds.labels(*labels, kind).inc(max(0.0, value))
    return 'measured'


@no_provider_call
def _run(tmpdir, *args) -> None:
    started = time.thread_time()
    outcome = 'failed'
    try:
        outcome = measure(*args)
    except _Unclear:
        outcome = 'unclear'
    except Exception as error:
        logger.info('event=refused_speech outcome=failed exception_type=%s', type(error).__name__)
    finally:
        tmpdir.cleanup()
        _slot.release()
        files.labels(outcome).inc()
        cpu.inc(time.thread_time() - started)


def _copy(paths):
    tmpdir = tempfile.TemporaryDirectory(prefix='omi-refused-speech-')
    try:
        copies = [str(shutil.copy2(path, Path(tmpdir.name) / Path(path).name)) for path in paths]
        return tmpdir, copies
    except BaseException:
        tmpdir.cleanup()
        raise


async def launch(*, store, uid, sid, cid, source, device, content_id, paths) -> None:
    """Copy one sampled upload and measure it detached. Never raises and never waits for the measurement."""
    if not refused_speech_selected(content_id) or not device:
        return
    if not _slot.acquire(blocking=False):
        files.labels('busy').inc()
        return
    tmpdir = None
    try:
        size = sum(Path(path).stat().st_size for path in paths)
        if size > MAX_BYTES or len({Path(path).name for path in paths}) != len(paths):
            files.labels('too_large').inc()
            _slot.release()
            return
        tmpdir, copies = await run_blocking(sync_executor, _copy, paths)
        submit_with_context(sync_executor, _run, tmpdir, store, uid, sid, cid, source, device, content_id, copies)
    except Exception as error:
        if tmpdir is not None:
            tmpdir.cleanup()
        _slot.release()
        files.labels('failed').inc()
        logger.info('event=refused_speech outcome=not_started exception_type=%s', type(error).__name__)
