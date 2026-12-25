"""Keep an exact copy of an upload refused only because the phone's device id changed (SCA-9435).

The refusal stays a 409 and the phone keeps its own copy. Saving changes no transcript, minutes, summary or
playback list; it exists so the audio outlives the phone's 60-day upload limit. Each file becomes a separate
original in the existing archive (``record_wal_original``), read back before it counts as saved.
"""

import asyncio
import logging
import threading
import time
from datetime import datetime

from prometheus_client import Counter

from config.account_cloud_sync import account_cloud_sync_setting
from config.batch_pipeline_record_wal_handoff import device_save_selected
from config.record_audio import record_identity
from config.record_wal_duplicate import DEVICE_ORIGINAL_FIELD, DEVICE_ORIGINAL_IDS_FIELD, MAX_ORIGINALS
from database import record_wal_handoff as receipts, recording_time_owner
from database.batch_pipeline_privacy import BatchPrivacyBlocked, read_batch_owner_snapshot
from database.record_wal_capacity import CapacityExceeded
from utils.batch_pipeline import record_wal_device_shadow as shadow
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_wal_original import Original
from utils.batch_pipeline.record_wal_sample import read_staged_packets
from utils.executors import db_executor, run_blocking, sync_executor
from utils.sync.files import detect_source_from_filenames

logger = logging.getLogger(__name__)

# The refused phone waits for this. A file still in flight at the deadline finishes; the rest wait for its next try.
DEADLINE_SECONDS = 20
# The upload route's own limit on audio outside its recording.
WINDOW_SECONDS = 1800

results = Counter(
    'omi_record_wal_handoff_device_save_total',
    'Uploads refused only for a changed device id, by whether every file has a verified server copy (saved, already) '
    'or why not',
    ['result'],
)
files_saved = Counter(
    'omi_record_wal_handoff_device_save_files_total', 'Files newly saved and read back from those uploads'
)
audio_seconds = Counter(
    'omi_record_wal_handoff_device_save_audio_seconds_total', 'Audio seconds in those newly saved files'
)
for _result in ('saved', 'already', 'incomplete'):
    results.labels(_result)

_slots = threading.BoundedSemaphore(4)
_running: set[asyncio.Future] = set()


class Refused(Exception):
    """This upload may not be saved. ``args[0]`` is the counted reason."""


def _in_window(row, entry) -> bool:
    start, end = row.get('started_at'), row.get('finished_at')
    if not all(isinstance(at, datetime) and at.tzinfo is not None for at in (start, end)):
        return False
    first, last = recording_time_owner.span([entry])
    return start.timestamp() - WINDOW_SECONDS <= first and last <= end.timestamp() + WINDOW_SECONDS


def _in_gap(view, uid, cid, session_id, previous, row, files) -> bool:
    """Audio after the earlier recording but outside this one's own times, by no more than the window.

    The phone names this recording, yet the server may have started it late or ended it early. Refused if any other
    recording of the session, kept or deleted, may hold that time.
    """
    if not all(receipts.original_after(previous, entry) and _in_window(row, entry) for entry in files):
        return False
    return not recording_time_owner.held_by_another(
        view, uid, cid, session_id, files, since=previous['finished_at'].timestamp()
    )


def _eligible(view, uid, cid, source, device, session_id, files):
    """Everything a saved copy depends on, from one snapshot; ``Refused`` otherwise. Re-read by every write."""
    if not device_save_selected(uid):
        raise Refused('off')
    skipped, _, session, authority, generation = shadow.origin(
        view, uid, cid, source, device, session_id, other_session=True
    )
    if skipped:
        raise Refused(skipped)
    row, user = authority['conversations'][cid], authority['user']
    if account_cloud_sync_setting(user) is not True:
        raise Refused('skip_privacy')
    if row.get('record_audio_closed') is not True:
        raise Refused('skip_open')
    # A v3 card is replaced and retired by later passes. Only the recording itself may hold copies.
    if (
        row.get('v3_derived')
        or row.get('record_lane_owner') != 'batch_live_v1'
        or not receipts.python_owns_recording(view, uid, record_identity(uid, cid)[0])
    ):
        raise Refused('skip_owner')
    first = session.get('conversation_id')
    if first == cid:
        fits = all(_in_window(row, entry) for entry in files)
        if fits and row['external_data']['recording_origin_id'] != session_id:
            # The server bound this id to the recording after another had started it. The id may since have moved on
            # to a later recording, so the audio may be here only if no other recording of the id can hold it.
            fits = not recording_time_owner.held_by_another(
                view, uid, cid, session_id, files, since=row['started_at'].timestamp()
            )
    else:
        # The id began in an earlier recording. Erasing that one never reaches this archive, so none of its audio may
        # be here.
        if not isinstance(first, str) or not first or '/' in first:
            raise Refused('skip_origin')
        read_batch_owner_snapshot(
            view.client,
            view.transaction,
            uid,
            conversation_ids=(first,),
            expected_generation=generation,
            snapshots=(earlier := {}),
            read_budget=view.read_budget,
        )
        previous = earlier['conversations'][first]
        fits = not receipts.original_blocked(previous) and (
            all(receipts.original_in_target(previous, row, entry) for entry in files)
            or _in_gap(view, uid, cid, session_id, previous, row, files)
        )
    if not fits:
        raise Refused('skip_window')
    binding = dict(
        first_conversation_id=first,
        recording_origin_id=session_id,
        source=source,
        client_device_id=row['client_device_id'],
    )
    return row, generation, user.get('data_protection_level', 'enhanced'), binding


def _describe(paths, source, deadline):
    """Each staged file with its exact identity, in upload order."""
    described: dict = {}
    budget = ArtifactReadBudget(deadline, 0, 0)
    read_staged_packets(paths, budget, descriptors=described, normalize_opus_names=True)
    names = [str(path).rsplit('/', 1)[-1] for path in paths]
    files: list[dict] = [described[name] for name in names if name in described]
    if len(files) != len(paths) or any(
        entry['codec'] != 'opus'
        or entry['sample_rate'] != 16000
        or detect_source_from_filenames([entry['name']]).value != source
        for entry in files
    ):
        raise Refused('unsupported')
    return files


async def _save(*, store, uid, cid, content_id, paths, source, device, session_id, begin, deadline):
    """``(result, sha256 of every file)`` once all are saved, else ``(result, ())``."""
    files = await run_blocking(sync_executor, _describe, paths, source, deadline)

    def eligible(view):
        return _eligible(view, uid, cid, source, device, session_id, files)

    def read():
        found = store.run_read_only(eligible, deadline=deadline)
        return *found, set(receipts.original_ids(found[0], DEVICE_ORIGINAL_IDS_FIELD))

    row, generation, protection, binding, saved = await run_blocking(db_executor, read)

    def authorized(view, _):
        try:
            return eligible(view)[1:] == (generation, protection, binding)
        except Refused:
            return False

    upload = dict(client_device_id=device, content_id=content_id)
    originals = [
        Original(uid, cid, generation, protection, entry, binding, authorized, upload=upload) for entry in files
    ]
    missing = [
        (path, original) for path, original in zip(paths, originals) if receipts.JOB_PREFIX + original.key not in saved
    ]
    digests = tuple(entry['sha256'] for entry in files)
    if not missing:
        return 'already', digests
    if not begin:
        return 'repeat', ()
    if row.get(DEVICE_ORIGINAL_FIELD, 0) + len(missing) > MAX_ORIGINALS:
        return 'conversation_full', ()
    for path, original in missing:
        if time.monotonic() >= deadline:
            return 'incomplete', ()
        await original.retain(store, path)
        files_saved.inc()
        audio_seconds.inc(original.file['sample_count'] / original.file['sample_rate'])
    return 'saved', digests


async def _outcome(**upload):
    try:
        return await _save(**upload)
    except Refused as refused:
        return refused.args[0], ()
    except BatchPrivacyBlocked:
        return 'skip_privacy', ()
    except CapacityExceeded:
        return 'capacity', ()
    except ArtifactReadLimit:
        return 'timed_out', ()
    except Exception as error:
        # The phone still has the audio and tries again; an unaccepted reservation is reclaimed by cleanup.
        logger.warning('event=record_wal_device_save outcome=failed exception_type=%s', type(error).__name__)
        return 'failed', ()


async def observe_and_save(*, artifacts, **upload) -> tuple[str, ...]:
    """Count the refused upload, then save it. The digests of its files if all are safely stored. Never raises."""
    held = await shadow.observe(artifacts=artifacts, **upload)
    if not device_save_selected(upload['uid']):
        return ()
    if held == 'full':
        # Every packet is already in the recording's own audio.
        results.labels('held').inc()
        return ()
    if not _slots.acquire(blocking=False):
        results.labels('busy').inc()
        return ()
    # A repeat within the count's memo may already be held in full, so it only reports copies saved earlier.
    task = asyncio.ensure_future(
        _outcome(begin=held != shadow.REPEAT, deadline=time.monotonic() + DEADLINE_SECONDS, **upload)
    )
    _running.add(task)

    def finished(done):
        _running.discard(done)
        _slots.release()
        if not done.cancelled():
            results.labels(done.result()[0]).inc()

    task.add_done_callback(finished)
    try:
        # The work outlives a slow answer, so a stored file is still accepted and found by the next try.
        _, digests = await asyncio.wait_for(asyncio.shield(task), DEADLINE_SECONDS + 5)
        return digests
    except TimeoutError:
        return ()
