"""Measure exact coverage after a session refusal. Never dispatch, acknowledge or retain.

The counter counts requests. Join the bounded outcome on the normal decision event to
the first 503 in request metadata for a per-interval estimate. No new identifier or cache.
"""

import asyncio
import hashlib
from functools import partial
import threading
import time
from types import SimpleNamespace

from prometheus_client import Counter

from config.record_wal_rollover_shadow import selected
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline import record_wal_packet_diff as packets, record_wal_rollover as rollover
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.executors import run_blocking, sync_executor
from utils.sync.content_id import sync_content_id_from_claims
from utils.sync.files import detect_source_from_filenames, get_opus_decoder_class
from utils.other.raw_audio import wal_packets
from utils.batch_pipeline.audio import audio_unit, RATE

_slot = threading.BoundedSemaphore(1)
_SECONDS = 2.0
_cpu = Counter(
    'omi_record_wal_handoff_rollover_probe_cpu_seconds', 'Worker thread CPU seconds spent on session refusal probes'
)
_bytes = Counter('omi_record_wal_handoff_rollover_probe_bytes', 'Artifact bytes received by session refusal probes')


def _decode(path, file, budget):
    # The normal decoder removes its input. Read only the bound Opus bytes here.
    with open(path, 'rb') as stream:
        raw = stream.read(file['size'] + 1)
    if hashlib.sha256(raw).hexdigest() != file['sha256'] or file['sample_rate'] != RATE:
        raise ValueError('unbound or unsupported WAL')
    decoder = get_opus_decoder_class()(RATE, 1)
    pcm = bytearray()
    for packet in wal_packets(raw):
        budget.timeout(1)
        frame = decoder.decode(packet, frame_size=file['frame_size'])
        if len(frame) != 2 * file['frame_size']:
            raise ValueError('incomplete frame')
        pcm.extend(frame)
    if not pcm or len(pcm) != 2 * file['sample_count']:
        raise ValueError('incomplete WAL')
    return audio_unit(file['capture_start'], bytes(pcm))


def _compare(store, uid, cid, source, device, content_id, origin, first, paths, artifacts, covered, deadline):
    budget = ArtifactReadBudget(deadline, 16 * 1024 * 1024, 32)
    start = time.thread_time()
    try:
        descriptors = {}
        try:
            staged = rollover.read_staged_packets(
                paths, budget, descriptors=descriptors, normalize_opus_names=True, raise_on_read_error=True
            )
        except OSError:
            return 'unknown'
        files = list(descriptors.values())
        if len(files) != 1 or not staged or not staged[0][2]:
            return 'unsupported'
        file = files[0]
        if (
            detect_source_from_filenames([file['name']]).value != source
            or sync_content_id_from_claims(uid, [(file['name'], file['sha256'])]) != content_id
            or file['sample_count'] > 300 * file['sample_rate']
        ):
            return 'unsupported'

        def snapshot(view):
            return rollover.read_rollover_snapshot(view, uid, cid, source, device, content_id, origin, first, files)

        before = store.run_read_only(snapshot, deadline=deadline)
        if not before:
            return 'authority_refused'
        if len(before.jobs) > 4:
            return 'over_limit'
        canonical = artifacts()
        # A normal artifact read can mint a privacy token. This factory returns a fresh store.
        canonical.authorize_read = partial(canonical.authorize_read, allow_token_mint=False)
        proof = SimpleNamespace(reason=None)
        result = packets.verdict(
            paths,
            uid,
            cid,
            source,
            device,
            store,
            budget,
            enforce=True,
            jobs=before.jobs,
            files=staged,
            artifacts=canonical,
            allow_chunk_windows=False,
            proof=proof,
            attestation=before.intake.get(rollover.SOURCE_FIELD),
        )
        if proof.reason in ('ineligible_jobs', 'attestation_mismatch') or result.state == 'authority_refused':
            return 'authority_refused'
        duration = sum(packet.ticks for _, _, frames in staged for packet in frames) / rollover.CLOCK_RATE
        if (
            result.state == 'matched'
            and result.matched_seconds == duration
            and not result.unmatched_seconds
            and not result.unmatched_runs
        ):
            outcome = 'exact_packets'
        elif result.state in {'not_attested', 'no_live_packets', 'partial', 'unmatched'}:
            budget.timeout(1)
            if any(not 0 < job['duration_seconds'] <= 600 for job in before.jobs):
                return 'over_limit'
            fetched = False

            def fetch(item):
                nonlocal fetched
                # Materialization fills holes with zeros. Never accept synthetic silence.
                _, refs = canonical.load_record_source_table(item, read_budget=budget)
                end = 0
                for ref in refs:
                    # Raw-live frame-table lookups can escape the read budget. Only the
                    # packet proof above may use them, never this PCM fallback.
                    if not ref['path'].startswith(f'chunks/{uid}/{cid}/'):
                        raise ValueError('unsupported PCM source')
                    if ref['start_frame'] != end or ref['frames'] <= 0:
                        raise ValueError('noncontiguous source')
                    end += ref['frames']
                if end != round(item.duration_seconds * RATE):
                    raise ValueError('incomplete source')
                data = canonical.fetch_audio(item, read_budget=budget)
                fetched = True
                return data

            reasons = []
            try:
                unit = _decode(paths[0], file, budget)
            except OSError:
                return 'unknown'
            match = covered([unit], before.jobs, SimpleNamespace(fetch_audio=fetch), reasons.append)
            if match and not fetched:
                return 'unknown'
            outcome = 'exact_pcm' if match else (reasons[0] if reasons else 'unproven')
        elif result.state in {'over_limit', 'timed_out'}:
            return 'over_limit' if result.state == 'over_limit' else 'timeout'
        else:
            return 'unknown'
        budget.timeout(1)
        if store.run_read_only(snapshot, deadline=deadline) != before:
            return 'authority_refused'
        budget.timeout(1)
        return outcome
    except (BatchPrivacyBlocked, PermissionError):
        return 'authority_refused'
    except ArtifactReadLimit:
        return 'over_limit'
    except Exception:
        return 'unknown'
    finally:
        _cpu.inc(time.thread_time() - start)
        _bytes.inc(budget.received_bytes)


async def observe(store, uid, cid, source, device, content_id, origin, *, first, paths, artifacts, covered, excluded):
    if not selected(content_id):
        return None
    if (
        excluded
        or first == cid
        or source not in ('phone', 'omi')
        or len(paths) != 1
        or not all(isinstance(k, str) and k.strip() and k != '-' and '/' not in k for k in (origin, first, cid, device))
    ):
        return 'excluded'
    if not _slot.acquire(blocking=False):
        return 'busy'
    try:
        task = asyncio.ensure_future(
            run_blocking(
                sync_executor,
                _compare,
                store,
                uid,
                cid,
                source,
                device,
                content_id,
                origin,
                first,
                paths,
                artifacts,
                covered,
                time.monotonic() + _SECONDS,
            )
        )
    except Exception:
        _slot.release()
        return 'unknown'
    # Shield the worker: cancellation must not let a second reader into the same slot.
    task.add_done_callback(lambda _: _slot.release())
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=_SECONDS)
    except TimeoutError:
        return 'timeout'
    except Exception:
        return 'unknown'
