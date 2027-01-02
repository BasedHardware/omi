"""Read-only: how much of an upload refused only for its device id does the server already hold? (SCA-9435)

A phone's device id can change on an app re-sign or OS update, and its older recordings are then refused.
This compares those files with the target's committed audio by exact packet hash and counts the answer.
Even a full match changes nothing: the caller still answers 409 and the phone keeps its copy, because a
shared platform cannot prove it is the same phone. It writes no audio, record or job; one Redis marker
keeps a retried file from being compared, and counted, again within the coverage memo's lifetime, and one more says
whether a counted file was counted before. It runs after the refusal is decided, so the phone never waits for it.
"""

import asyncio
import hashlib
import json
import logging
import os
import shutil
import threading
import time
from collections import Counter as Counts
from pathlib import Path

from prometheus_client import Counter

from config import audio_archive
from config.batch_pipeline_record_wal_handoff import device_shadow_enabled
from config.record_audio import record_identity
from config.record_wal_identity import MAX_FILES
from database.batch_pipeline_privacy import BatchPrivacyBlocked, read_batch_owner_snapshot
from database.sync_record_wait_cache import (
    cached_coverage_wait,
    claim_device_shadow_file,
    remember_coverage_wait,
)
from utils.audio_timeline import windows_covered
from utils.batch_pipeline import record_wal_packet_diff as packets
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE
from config.capture_retention import RETAINED_AT
from config.record_wal_duplicate import MERGE_PLAN_FIELD, has_duplicate_custody
from database import record_wal_handoff as receipts
from utils.executor_marks import no_provider_call
from utils.executors import submit_with_context, sync_executor
from utils.other import storage

logger = logging.getLogger(__name__)

# The packet verdict's own words, except the three answers this exists to count.
_ANSWERS = {'matched': 'full', 'partial': 'partial', 'unmatched': 'none'}
# Says nothing about these bytes, so the next retry compares them again.
_RETRY = packets.RETRYABLE | {'authority_refused', 'skip_not_ready'}

results = Counter(
    'omi_record_wal_handoff_device_shadow_total',
    'Expired uploads refused only for their device id: exact packets the record already holds (full, partial, none), '
    'or why that is unknown. session: the recording id names this conversation (bound) or an earlier one (rollover). '
    'seen: the first such count of this file in 35 days, a repeat, several files in one upload (bundle), or not known (-)',
    ['result', 'session', 'seen'],
)
audio_seconds = Counter(
    'omi_record_wal_handoff_device_shadow_audio_seconds_total',
    'Audio seconds in those compared uploads that the record holds (matched) or lacks (unmatched)',
    ['outcome', 'seen'],
)
details = Counter(
    'omi_record_wal_handoff_device_shadow_detail_total',
    'The same compared uploads. overlap: frame times overlap in the live packs (none, empty: at a packet without '
    'audio, audio). order: the packets follow each other in the live packets with nothing between them (exact), also '
    'with a pause in the live times, which the comparison itself never matches (paused), the live capture has more '
    'between them (broken, server_extra), the phone has packets the server could not decode (undecoded) or does not '
    'hold (phone_extra), or no packet pins the file (-). '
    'playback: the recording lists every second of it and those pieces are stored now (listed), the list lacks some '
    '(missing), a listed piece is not stored (gone), the list has no spans (unknown), or the check failed (error)',
    ['result', 'overlap', 'order', 'playback', 'seen'],
)
for _result in _ANSWERS.values():
    for _session in ('bound', 'rollover'):
        for _file in ('first', 'repeat'):
            results.labels(_result, _session, _file)

# Separate from the packet diff's slot: this must never make a real upload's proof answer busy.
_slot = threading.BoundedSemaphore(1)
# Under ``syncing/``: a hard link cannot cross filesystems.
_LINKS = Path('syncing') / '.device-shadow'


def lifecycle_blocked(row) -> bool:
    """Merge, deletion, retention or lock state under which a record may not release an upload's phone copy."""
    return (
        RETAINED_AT in row
        or receipts.original_blocked(row)
        or has_duplicate_custody(row)
        or any(
            row.get(k)
            for k in (
                'deleted',
                'discarded',
                'smart_merge',
                'is_locked',
                'deferred',
                'uses_custom_stt',
                'record_audio_removal_pending',
                'v3_audio_purge_pending',
                'v3_audio_purge_intakes',
                'sync_merged_into',
                'sync_merged_from',
                'merge_job_id',
                'v3_claims_transferred_to',
                MERGE_PLAN_FIELD,
            )
        )
    )


def same_platform(stored, sent) -> bool:
    """Both ids are ``{platform}_{hash}`` with one platform. A filter, never proof of one phone."""
    if not isinstance(stored, str) or not isinstance(sent, str) or stored == sent:
        return False
    platform, separator, _ = stored.partition('_')
    return bool(platform and separator) and sent.startswith(platform + '_')


def _authorize(view, uid, cid, source, device, session_id):
    """``(skip reason, session kind, comparison inputs)`` from one snapshot of the complete rows."""
    authority: dict = {}
    generation = read_batch_owner_snapshot(
        view.client,
        view.transaction,
        uid,
        conversation_ids=(cid,),
        expected_generation=None,
        snapshots=authority,
        read_budget=view.read_budget,
    )
    row = authority['conversations'][cid]
    stored = row.get('client_device_id')
    if row.get('source') != source or not same_platform(stored, device):
        return 'skip_platform', '-', None
    external = row.get('external_data')
    if not session_id or not isinstance(external, dict) or external.get('recording_origin_id') != session_id:
        return 'skip_origin', '-', None
    ref = view.client.collection('users').document(uid).collection('recording_sessions').document(session_id)
    binding = ref.get(transaction=view.transaction, timeout=view.read_budget.timeout(2), retry=None).to_dict() or {}
    if binding.get('uid') != uid or binding.get('recording_session_id') != session_id:
        return 'skip_origin', '-', None
    session = 'bound' if binding.get('conversation_id') == cid else 'rollover'
    if lifecycle_blocked(row) or row.get('private_cloud_sync_enabled') is not True:
        return 'skip_lifecycle', session, None
    intake = view.get('intakes', 'bp_' + record_identity(uid, cid)[0])
    jobs = [view.get('jobs', segment) for segment in intake.get('segment_ids') or []]
    if (
        row.get('record_audio_closed') is not True
        or any(row.get(key) for key in ('record_audio_partial', 'record_upload_failed', 'record_wal_handoff_present'))
        or not jobs
        or any(job.get('state') != 'committed' or job.get('privacy_generation') != generation for job in jobs)
    ):
        return 'skip_not_ready', session, None
    return None, session, (stored, jobs, packets.current_attestation(intake, row), bool(intake.get('coalesce_group')))


def _playback(uid, cid, files, windows, budget) -> str:
    """Can the person hear every one of these seconds? A listed piece whose object is gone plays as silence."""
    known = windows_covered(files, windows)
    if not known:
        return 'unknown' if known is None else 'missing'
    named = {round(float(stamp), 3) for file in files for stamp in file.get('chunk_timestamps') or ()}
    stored = [
        {'start': span['start'], 'end': span['start'] + span['samples'] / span['sample_rate']}
        for chunk in storage.list_audio_chunks(
            uid,
            cid,
            timeout=budget.timeout(2),
            deadline=budget.deadline,
            max_count=packets.MAX_SLICES,
            require_archive=True,
            include_raw=audio_archive.admitted(uid, 'READ'),
        )
        if round(chunk['timestamp'], 3) in named and (span := chunk.get('span'))
    ]
    return 'listed' if windows_covered([{'chunk_spans': stored}], windows) else 'gone'


def _sequence(evidence, budget):
    """``(order, places)``: each file against the live packets by hash, order and count alone, whatever the live times.

    The packet verdict expects sound without a break, so it never matches a file recorded across a pause. A packet
    stored only once pins the file to its place. ``paused``: every packet is there, with nothing between them.
    ``server_extra``: also every packet, but the live capture has more between them. ``undecoded``: the only packets
    not there are ones the live server stored but could not decode. ``phone_extra``: the phone holds other packets.
    """
    places = [(run, position) for run, held in enumerate(evidence.runs) for position in range(len(held))]
    live = [evidence.runs[run][position].identity for run, position in places]
    counted = Counts(live)
    only = {identity: at for at, identity in enumerate(live) if counted[identity] == 1}
    found, claimed, orders = {}, set(), set()
    for name, _, wal in evidence.files:
        budget.timeout(2)
        sent = [packet.identity for packet in wal]
        pins = [(index, only[identity]) for index, identity in enumerate(sent) if identity in only]
        if not pins or any(left[1] >= right[1] for left, right in zip(pins, pins[1:])):
            return '-', None
        (first, start), (last, end) = pins[0], pins[-1]
        # Before the first pin and after the last, the live packets must reach as far as the file does.
        spans = [(0, first, max(0, start - first), start), (last + 1, len(sent), end + 1, end + len(sent) - last)]
        spans += [(a + 1, b, x + 1, y) for (a, x), (b, y) in zip(pins, pins[1:])]
        where = dict(pins)
        for a, b, x, y in spans:
            if sent[a:b] == live[x:y]:
                where.update(zip(range(a, b), range(x, y)))
                continue
            held = iter(live[x:y])
            if all(identity in held for identity in sent[a:b]):
                orders.add('server_extra')
                continue
            stored = Counts(live[x:y])
            lacking = [identity for identity in sent[a:b] if not stored[identity]]
            orders.add('undecoded' if lacking and all(i[0] in evidence.empty for i in lacking) else 'phone_extra')
        if claimed.intersection(where.values()):
            return '-', None
        claimed.update(where.values())
        found[name] = {index: places[at] for index, at in where.items()}
    for order in ('phone_extra', 'undecoded', 'server_extra'):
        if order in orders:
            return order, None
    admitted = all(evidence.admitted.issuperset(where.values()) for where in found.values())
    return ('paused', found) if found and admitted else ('-', None)


def _detail(uid, cid, result, evidence, budget) -> tuple[str, str, str]:
    """``(overlap, order, playback)`` for one compared upload. A full match alone is not yet safe to confirm."""
    overlap = 'none' if not evidence.overlaps else 'audio' if 'audio' in evidence.overlaps else 'empty'
    order, files = 'exact', evidence.placed
    if result != 'full':
        order, files = _sequence(evidence, budget)
        if files is None:
            return overlap, order, '-'
    runs, windows = evidence.runs, []
    for placed in files.values():
        where = [placed[index] for index in sorted(placed)]
        for (run, position), after in zip(where, where[1:]):
            if after != ((run, position + 1) if position + 1 < len(runs[run]) else (run + 1, 0)):
                return overlap, 'broken', '-'
        spans: list[list[int]] = []
        for run, position in where:
            packet = runs[run][position]
            if spans and abs(packet.start - spans[-1][1]) <= 96:
                spans[-1][1] = packet.start + packet.ticks
            else:
                spans.append([packet.start, packet.start + packet.ticks])
        # Listed spans are rounded to the millisecond.
        windows += [(start / CLOCK_RATE + 0.002, end / CLOCK_RATE - 0.002) for start, end in spans]
    try:
        return overlap, order, _playback(uid, cid, evidence.row.get('audio_files'), windows, budget)
    except Exception as error:
        logger.info('event=record_wal_device_shadow outcome=playback_failed exception_type=%s', type(error).__name__)
        return overlap, order, 'error'


def _compare(store, uid, cid, paths, source, device, session_id, artifacts, deadline):
    """``(result, session kind, packet verdict, detail)``. Never raises."""
    session = '-'
    budget = ArtifactReadBudget(deadline, packets.MAX_MANIFEST_TOTAL, packets.MAX_OBJECTS)
    try:
        skipped, session, inputs = store.run_read_only(
            lambda view: _authorize(view, uid, cid, source, device, session_id), deadline=budget.deadline
        )
        if inputs is None:
            return skipped, session, None, None
        stored, jobs, attestation, coalesced = inputs
        evidence = packets.Evidence()
        # Read as the record's own device: every other authority check in the verdict still applies.
        verdict = packets.verdict(
            paths,
            uid,
            cid,
            source,
            stored,
            store,
            budget,
            attestation=attestation,
            jobs=jobs,
            artifacts=artifacts,
            coalesced=coalesced,
            evidence=evidence,
        )
        result = _ANSWERS.get(verdict.state, verdict.state)
        detail = _detail(uid, cid, result, evidence, budget) if result in _ANSWERS.values() else None
        return result, session, verdict, detail
    except BatchPrivacyBlocked:
        return 'skip_privacy', session, None, None
    except ArtifactReadLimit:
        return 'timed_out', session, None, None
    except Exception as error:
        logger.info('event=record_wal_device_shadow outcome=check_failed exception_type=%s', type(error).__name__)
        return 'check_failed', session, None, None


def _seen(content_id, paths, result, detail) -> str:
    """``first`` or ``repeat`` for this file, so rates can count each file once however often a phone offers it.

    Only a finished comparison marks the file as answered. A skipped or failed check has its own marker, so the file
    still counts later. An upload with several files has one answer for all of them, so it is counted apart and marks none.
    """
    if len(paths) != 1:
        return 'bundle'
    answered = result in _ANSWERS.values() and not (detail and detail[-1] == 'error')
    # One file's ``content_id`` covers its account, name and bytes, keyed with a server secret: the marker cannot be
    # traced to any of them.
    file = hashlib.sha256(content_id.encode()).hexdigest()
    return claim_device_shadow_file('answered' if answered else 'failed', file)


@no_provider_call
def _run(store, uid, cid, content_id, paths, source, device, session_id, artifacts, deadline) -> None:
    """Compare and count one refused upload, after its answer."""
    scope = json.dumps([uid, cid, content_id, device, session_id])
    key = 'device_shadow_v1:' + hashlib.sha256(scope.encode()).hexdigest()
    if cached_coverage_wait(key):
        return
    result, session, verdict, detail = _compare(store, uid, cid, paths, source, device, session_id, artifacts, deadline)
    if result not in _RETRY:
        remember_coverage_wait(key)
    seen = _seen(content_id, paths, result, detail)
    results.labels(result, session, seen).inc()
    if detail is not None:
        details.labels(result, *detail, seen).inc()
    matched = unmatched = 0.0
    if verdict is not None and result in _ANSWERS.values():
        matched, unmatched = verdict.matched_seconds, verdict.unmatched_seconds
        audio_seconds.labels('matched', seen).inc(matched)
        audio_seconds.labels('unmatched', seen).inc(unmatched)
    logger.info(
        'event=record_wal_device_shadow result=%s session=%s matched_seconds=%.1f unmatched_seconds=%.1f '
        'overlap=%s order=%s playback=%s seen=%s',
        result,
        session,
        matched,
        unmatched,
        *(detail or ('-', '-', '-')),
        seen,
    )


def _count_unstarted(result) -> None:
    results.labels(result, '-', '-').inc()


def launch(**upload) -> None:
    """Count one refused upload after its answer. Never raises: the refusal is already decided."""
    try:
        if device_shadow_enabled():
            _launch(**upload)
    except Exception as error:
        try:
            _count_unstarted('check_failed')
            logger.info('event=record_wal_device_shadow outcome=not_run exception_type=%s', type(error).__name__)
        except Exception:
            pass


def _launch(*, store, uid, cid, content_id, paths, source, device, session_id, artifacts) -> None:
    """Link the staged files and compare them detached.

    Synchronous on purpose, as in ``refused_speech``: with no await, a cancelled request cannot stop between taking
    the slot and handing the files over. The future's callback owns cleanup. Time spent queued counts against the
    limit: a comparison no worker has started by then is cancelled, which removes its links and frees the slot.
    """
    loop, seconds = asyncio.get_running_loop(), packets.DEADLINE_SECONDS
    if len(paths) > MAX_FILES:
        # The links are made on the event loop, so they must stay few.
        _count_unstarted('over_limit')
        return
    if not _slot.acquire(blocking=False):
        # Nothing was read, and asking Redis here would hold the reply.
        _count_unstarted('skipped_busy')
        return

    def finish(done=None):
        shutil.rmtree(_LINKS, ignore_errors=True)
        _slot.release()
        if done is not None and done.cancelled():
            _count_unstarted('timed_out')

    try:
        # Left only by a killed process, whose id may differ: the image runs one process per container.
        shutil.rmtree(_LINKS, ignore_errors=True)
        _LINKS.mkdir(parents=True)
        links = [str(_LINKS / Path(path).name) for path in paths]
        for path, link in zip(paths, links):
            os.link(path, link)
        deadline = time.monotonic() + seconds
        future = submit_with_context(
            sync_executor, _run, store, uid, cid, content_id, links, source, device, session_id, artifacts, deadline
        )
    except Exception:
        finish()
        raise
    future.add_done_callback(finish)
    loop.call_later(seconds, future.cancel)
