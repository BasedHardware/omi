"""One time-boxed, counts-only alignment probe for native record uploads."""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from collections import Counter
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass
import functools
import hashlib
import json
import os
from pathlib import Path
import re
from struct import error as StructError
import threading
import time
from typing import Any

from cryptography.exceptions import InvalidTag
from google.api_core.exceptions import GoogleAPICallError
from prometheus_client import Counter as Metric

from config.audio_archive import derived_audio_bucket
from config.record_wal_sample import ATTEMPT_SECONDS, metric_revision, slot_at
from config.record_wal_storage import raw_live_regional_bucket
from database import raw_live_routes, record_wal_sample as state
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.record_wal_handoff import HandoffConflict
from database.batch_pipeline_store import FirestoreStore
from utils import encryption
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_wal_alignment import CLOCK_RATE, Packet, index_live, overlap, tick
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor
from utils.wal_source_positions import live_fields
from utils.other.audio_frame_table import FRAME_SCHEMA, MAX_MANIFEST_BYTES, media_name, validate_frames
from utils.other.audio_opus import opus_packet_samples
from utils.other.raw_audio import WAL_FORMAT, filename_provenance, wal_packets
from utils.other.raw_live_source import receipt_bucket
from utils.other.storage import get_private_cloud_sync_bucket

MAX_WAL_BYTES = 8 * 1024 * 1024
MAX_MANIFEST_TOTAL = 16 * 1024 * 1024
MAX_PACKS = 6
MAX_FILES = 20
MAX_PACKETS = 50_000
_SHA256 = re.compile(r"[0-9a-f]{64}")

attempts = Metric('omi_record_wal_handoff_sample_attempts_total', 'One-time sampling attempts', ['outcome', 'revision'])
totals = Metric(
    'omi_record_wal_handoff_sample_totals_total',
    'Aggregate classified WAL payload plus framing bytes, or Opus ticks at 48 kHz',
    ['dispatch', 'classification', 'unit'],
)
offsets = Metric('omi_record_wal_handoff_sample_clock_offsets_total', 'Files with proved offsets', ['bucket'])
io_work = Metric('omi_record_wal_handoff_sample_io_total', 'Issued bounded sampler work', ['unit', 'revision'])

# The sync scrape profile deliberately omits global revision metadata. Publish
# four exact-revision children before the first scrape, even while sampling is
# off, so Release can distinguish observed zero from a missing guard series.
_REVISION = metric_revision()
if _REVISION:
    attempts.labels('claimed_slot', _REVISION)
    for unit in ('point_reads', 'gcs_requests', 'remote_bytes'):
        io_work.labels(unit, _REVISION)

_slot_lock = threading.Lock()
_latest_attempted = -1


@dataclass
class SampleReads:
    deadline: ArtifactReadBudget
    issued: int = 0

    def timeout(self, ceiling: float) -> float:
        if self.issued >= 10:
            raise ArtifactReadLimit('WAL sample point-read limit')
        result = self.deadline.timeout(ceiling)
        self.issued += 1
        return result


def _try_process_slot(slot: int) -> bool:
    global _latest_attempted
    with _slot_lock:
        if slot <= _latest_attempted:
            return False
        # Never immediately retry even an indeterminate create response.
        _latest_attempted = slot
        return True


def staged_provenance(path, *, normalize_names=False):
    info = filename_provenance(str(path))
    if normalize_names and info.get('codec') is None:
        # Older drain names can carry the opus_fs320 variant or a clock suffix.
        fields = Path(path).name.replace('_opus_fs320_', '_opus_', 1).split('_')
        if len(fields) >= 7:
            info = filename_provenance('_'.join([*fields[:6], fields[-1]]))
    return info


def read_staged_packets(
    paths: Sequence[str],
    budget: ArtifactReadBudget,
    *,
    descriptors=None,
    positions=False,
    normalize_opus_names=False,
    raise_on_read_error=False,
) -> list[tuple[str, int, list[Packet]]]:
    if not 0 < len(paths) <= MAX_FILES:
        raise ArtifactReadLimit('WAL sample file count')
    remaining = MAX_WAL_BYTES
    packet_count = 0
    files = []
    for path in map(Path, paths):
        budget.timeout(2)
        size = path.stat().st_size
        if not 0 < size <= remaining:
            raise ArtifactReadLimit('WAL sample staged bytes')
        remaining -= size
        info = staged_provenance(path, normalize_names=positions or normalize_opus_names)
        pcm = positions and info.get('codec') == 'pcm16'
        packets = []
        if (info.get('format') == WAL_FORMAT or pcm) and info.get('channels') == 1:
            try:
                with path.open('rb') as stream:
                    raw = stream.read(size)
                    observed_size = os.fstat(stream.fileno()).st_size
                if len(raw) != size or observed_size != size:
                    raise OSError('WAL size changed during sampling')
                rate = info['sample_rate']
                if rate not in {8000, 12000, 16000, 24000, 48000}:
                    raise ValueError('unsupported sample geometry')
                cursor = 0 if positions else tick(info['capture_start'])
                for packet in wal_packets(raw):
                    packet_count += 1
                    if packet_count > MAX_PACKETS:
                        raise ArtifactReadLimit('WAL sample packet count')
                    budget.timeout(2)
                    if pcm and len(packet) % 2:
                        raise ValueError('unaligned PCM frame')
                    samples = len(packet) // 2 if pcm else opus_packet_samples(packet, rate)
                    if not 0 < samples <= rate * 120 // 1000:
                        raise ValueError('inconsistent WAL packet duration')
                    span = samples * CLOCK_RATE // rate
                    packets.append(Packet(hashlib.sha256(packet).hexdigest(), span, cursor, len(packet)))
                    cursor += span
                if descriptors is not None and packets:
                    frame_size = info.get('frame_size')
                    if (
                        (info.get('codec') == 'opus' or pcm)
                        and frame_size in {80, 160, 320, 480, 640, 960}
                        and all(packet.ticks * rate == frame_size * CLOCK_RATE for packet in packets)
                    ):
                        descriptors[path.name] = {
                            'name': path.name,
                            'sha256': hashlib.sha256(raw).hexdigest(),
                            'size': size,
                            'codec': info['codec'],
                            'sample_rate': rate,
                            'channels': 1,
                            'frame_size': frame_size,
                            'capture_start': info['capture_start'],
                            'frame_count': len(packets),
                            'sample_count': frame_size * len(packets),
                        }
            except (OSError, ValueError) as error:
                if raise_on_read_error and isinstance(error, OSError):
                    raise
                # A known-size unreadable file has ambiguous bytes but no
                # measured duration. Its valid siblings still contribute.
                packets.clear()
        files.append((path.name, size, packets))
    return files


def _first_page(bucket, prefix, page_size, budget):
    budget.begin()
    iterator = bucket.list_blobs(
        prefix=prefix,
        page_size=page_size,
        timeout=budget.timeout(2),
        retry=None,
    )
    return list(next(iterator.pages, ())), bool(iterator.next_page_token)


def _page(bucket, prefix, max_entries, budget):
    items, more = _first_page(bucket, prefix, max_entries + 1, budget)
    if more:
        raise ArtifactReadLimit('partial WAL sample inventory')
    if len(items) > max_entries:
        raise ArtifactReadLimit('WAL sample inventory object count')
    return items


def _has_chunks(bucket, prefix, budget):
    # This probe only certifies the empty set. Any object or continuation page
    # prevents a gap claim while preserving positive packet matches.
    try:
        items, more = _first_page(bucket, prefix, 1, budget)
    except GoogleAPICallError:
        return True
    return bool(items) or more


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _manifest(
    bucket, uid, cid, media, listed, budget, *, positions=False, strict_s1=False, receipt=None, evidence=None
):
    before = listed.metadata or {}
    live = media.metadata or {}
    pcm = positions and live.get('codec') == 'pcm16' and live.get('format') == 'pcm16le'
    if (
        not listed.name.startswith(f'audio-outbox/{uid}/{cid}/')
        or before.get('format') != 'audio-custody-manifest-v1'
        or before.get('conversation_id') != cid
        or before.get('encrypted') not in {'true', 'false'}
        or type(listed.size) is not int
        or not 0 < listed.size <= MAX_MANIFEST_BYTES
        or type(listed.generation) is not int
        or listed.generation <= 0
        or type(listed.metageneration) is not int
        or listed.metageneration <= 0
        or type(media.generation) is not int
        or media.generation <= 0
        or (not pcm and live.get('format') != WAL_FORMAT)
        or not _is_sha256(live.get('sha256'))
        or (not pcm and live.get('codec') != 'opus')
        or live.get('source_layout') != 'mono'
        or live.get('encrypted') not in {'true', 'false'}
        or live.get('conversation_id') != cid
        or live.get('clock_source') != 'server_projected'
        or live.get('consent_state') != 'private_cloud_sync_enabled'
        or live.get('custody_schema') != 'audio_custody_v1'
    ):
        raise ValueError('missing canonical WAL sample evidence')
    budget.begin()
    budget.reserve(listed.size)
    blob = bucket.blob(listed.name)
    raw = blob.download_as_bytes(
        raw_download=True,
        if_generation_match=listed.generation,
        if_metageneration_match=listed.metageneration,
        timeout=budget.timeout(2),
        retry=None,
    )
    if len(raw) != listed.size:
        raise ValueError('manifest length changed')
    budget.record_received(len(raw))
    if before['encrypted'] == 'true':
        raw = encryption.decrypt_audio_file(raw, uid)
    if hashlib.sha256(raw).hexdigest() != before.get('sha256'):
        raise ValueError('manifest digest changed')
    manifest = json.loads(raw)
    if not isinstance(manifest, dict):
        raise ValueError('manifest must be a JSON object')
    if manifest.get('schema') != 'audio_custody_v1' or manifest['media'] != {
        'bucket': bucket.name,
        'path': media.name,
        'generation': str(media.generation),
        'sha256': live.get('sha256'),
    }:
        raise ValueError('manifest does not bind live generation')
    capture = manifest['capture']
    rate = int(capture['sample_rate'])
    if rate not in {8000, 12000, 16000, 24000, 48000} or rate != int(live['sample_rate']):
        raise ValueError('manifest does not bind capture geometry')
    if capture['format'] != live['format'] or int(capture['channels']) != 1 or int(live['channels']) != 1:
        raise ValueError('unsupported live capture geometry')
    frames = manifest['frames']
    framed = live.get('frame_schema') == FRAME_SCHEMA
    if strict_s1 and (
        str(capture['sample_rate']) != '16000'
        or str(capture['channels']) != '1'
        or capture.get('codec', 'opus') != 'opus'
        or capture.get('source_layout', 'mono') != 'mono'
        or capture.get('capture_session_id', live.get('capture_session_id')) != live.get('capture_session_id')
    ):
        raise ValueError('inconsistent S1 capture')
    # Never drop a diagnostic frame from the source uniqueness check.
    total = validate_frames(
        frames, rate, allow_empty=not framed and not strict_s1, overlaps=None if evidence is None else evidence.overlaps
    )
    if receipt is not None and (
        (receipt['sample_rate'], receipt['samples']) != (rate, total)
        or (framed and capture.get('frame_schema') != FRAME_SCHEMA)
    ):
        raise ValueError('regional raw-live object differs from its receipt')
    result = []
    cursor = 0
    for frame in frames:
        budget.timeout(2)
        length = frame['bytes']
        digest = frame['sha256']
        header = 0 if pcm else 4
        if type(length) is not int or not header < length <= 65536 + header or not _is_sha256(digest):
            raise ValueError('invalid packet proof')
        if frame['byte_offset'] != cursor or (strict_s1 and type(frame['byte_offset']) is not int):
            raise ValueError('invalid packet offset')
        cursor += length
        samples = frame['samples']
        if not pcm and not framed and samples == 0:
            if evidence is not None:
                evidence.empty.add(digest)
            continue
        if not 0 < samples <= rate * 120 // 1000:
            raise ValueError('invalid frame duration')
        position = frame.get('source')
        source = (
            (position['capture_root'], position['clock_epoch'], position['source_frame'])
            if isinstance(position, dict)
            else None
        )
        if strict_s1 and source and (type(source[1]) is not int or type(source[2]) is not int):
            raise ValueError('invalid S1 ordinal')
        if pcm and length != frame['samples'] * 2:
            raise ValueError('PCM manifest byte length differs from sample count')
        fields = live_fields(position, source[2]) if positions and source else {}
        mark = fields.get('ring_mark')
        witness = (
            (mark['device'], mark['ring'], mark['seq'], mark['first'], tuple(mark['counts']))
            if mark and not pcm
            else None
        )
        result.append(
            Packet(
                digest,
                frame['samples'] * CLOCK_RATE // rate,
                tick(frame['start']),
                length - header,
                source,
                witness,
                fields.get('mic_sample') if pcm else None,
                fields.get('mic_epoch') if pcm else None,
                live['codec'],
            )
        )
    if cursor + (32 if live['encrypted'] == 'true' else 0) != media.size:
        raise ValueError('manifest does not cover live object length')
    manifest.clear()
    del raw
    return result


_NON_OPUS_LIVE_FORMATS = frozenset({'pcm16le', 'pcm8-u8', 'flac'})
_NON_OPUS_LIVE_CODECS = frozenset({'pcm16', 'pcm8', 'flac'})


def _is_non_opus_live_object(item) -> bool:
    """True for server-decoded/derived objects (e.g. pcm16le, flac) in ``raw-live/``."""
    live = item.metadata or {}
    fmt = live.get('format')
    codec = live.get('codec')
    if fmt == WAL_FORMAT or codec == 'opus':
        return False
    return fmt in _NON_OPUS_LIVE_FORMATS or codec in _NON_OPUS_LIVE_CODECS


def _list_bounded(bucket, prefix, max_entries, budget):
    """List up to ``max_entries`` objects under ``prefix``, charging one object read per page."""
    items = []
    page_size = min(max_entries + 1, 1000)
    budget.begin()
    iterator = bucket.list_blobs(
        prefix=prefix,
        page_size=page_size,
        timeout=budget.timeout(2),
        retry=None,
    )
    for page_index, page in enumerate(iterator.pages):
        if page_index > 0:
            budget.begin()
        budget.timeout(2)
        items.extend(page)
        if len(items) > max_entries:
            raise ArtifactReadLimit('WAL sample inventory object count')
    return items


_PARALLEL_IO_WORKERS = 4
_parallel_io_lock = threading.Lock()
_parallel_io_pool: ThreadPoolExecutor | None = None


def parallel_io_executor() -> ThreadPoolExecutor:
    """Return the shared, lazily-initialized 4-worker pool for record-WAL parallel reads."""
    global _parallel_io_pool
    pool = _parallel_io_pool
    if pool is None:
        with _parallel_io_lock:
            pool = _parallel_io_pool
            if pool is None:
                pool = ThreadPoolExecutor(
                    max_workers=_PARALLEL_IO_WORKERS,
                    thread_name_prefix='record-wal-io',
                )
                _parallel_io_pool = pool
    return pool


def run_parallel_io(tasks: Sequence[Callable[[], Any]], budget: ArtifactReadBudget) -> list[Any]:
    """Run bounded leaf I/O callables on ``parallel_io_executor()`` under ``budget``.

    Never tears down the shared pool on error/timeout so still-running GCS/Firestore
    workers keep occupying their slot until they finish, capping process-wide parallel reads.
    """
    if not tasks:
        return []
    abort = threading.Event()
    pool = parallel_io_executor()
    futures = {}
    results: list[Any] = [None] * len(tasks)

    def _run(task: Callable[[], Any]) -> Any:
        if abort.is_set() or time.monotonic() >= budget.deadline:
            raise ArtifactReadLimit('artifact read deadline')
        return task()

    try:
        for idx, task in enumerate(tasks):
            budget.timeout(2)
            fut = pool.submit(_run, task)
            futures[fut] = idx
        pending = set(futures)
        while pending:
            done, pending = wait(pending, timeout=budget.timeout(60), return_when=FIRST_EXCEPTION)
            if not done:
                raise ArtifactReadLimit('artifact read deadline')
            for fut in done:
                if fut.exception() is not None:
                    fut.result()
            for fut in done:
                results[futures[fut]] = fut.result()
        return results
    finally:
        abort.set()
        for fut in futures:
            fut.cancel()


def _regional_bucket(obj):
    """The regional archive holding ``obj``; None for the shared one, which attested slices leave unnamed."""
    regional = raw_live_regional_bucket()
    return obj.bucket if regional and obj.bucket.name == regional else None


def slice_address(entry):
    return entry.get('bucket'), entry['path'], entry['generation']


def pack_address(obj):
    """``obj`` as ``slice_address`` names it, so equal paths in two archives never match each other."""
    regional = _regional_bucket(obj)
    return regional and regional.name, obj.name, obj.generation


def _committed_receipts(uid, cid, max_entries, budget):
    budget.begin()
    receipts = raw_live_routes.committed_receipts(uid, cid, limit=max_entries + 1, timeout=budget.timeout(2))
    if len(receipts) > max_entries:
        raise ArtifactReadLimit('WAL packet diff regional receipt count')
    return receipts


def _shared_packs(uid, media, manifests):
    needed = {media_name(item.name, uid) for item in media}
    prefix = f'audio-outbox/{uid}/'
    by_name = {}
    for manifest in manifests:
        name = manifest.name[len(prefix) :].rsplit('/', 1)[0]
        if name not in needed:
            continue
        if name in by_name:
            raise ValueError('conflicting live manifests')
        by_name[name] = manifest
    return [(item, by_name[media_name(item.name, uid)], None) for item in media]


def _regional_packs(uid, cid, regional, receipts, media, manifests):
    """Pair regional Opus packs by committed receipt: a listed object without one is an unfinished write.

    As in ordinary playback, a receipt whose exact objects are gone fails the read. The pack is never skipped.
    """
    media = {item.name: item for item in media}
    manifests = {item.name: item for item in manifests}
    packs = []
    for receipt in receipts:
        if receipt['bucket'] != regional or not receipt['path'].startswith(f'raw-live/{uid}/{cid}/'):
            raise ValueError('regional raw-live inventory scope mismatch')
        pair = media.get(receipt['path']), manifests.get(receipt['manifest_path'])
        for item, prefix in zip(pair, ('', 'manifest_')):
            if (
                item is None
                or str(item.generation) != receipt[f'{prefix}generation']
                or (item.metadata or {}).get('sha256') != receipt[f'{prefix}sha256']
            ):
                raise ValueError('regional raw-live object differs from its receipt')
        if not _is_non_opus_live_object(pair[0]):
            packs.append((*pair, receipt))
    return packs


def pack_span(media) -> tuple[int, int] | None:
    """When a listed pack was captured, in ticks of the server clock; None if its metadata does not say."""
    listed = media.metadata or {}
    try:
        start, end = tick(float(listed['capture_start'])), tick(float(listed['capture_end']))
    except (KeyError, TypeError, ValueError):
        return None
    return (start, end) if start < end else None


def read_opus_manifest_inventory(
    uid,
    cid,
    budget,
    *,
    versions=None,
    max_listed=MAX_PACKS,
    max_packs=MAX_PACKS,
    max_workers=4,
    strict_s1=False,
    first: tuple[Callable[[int, int], bool], Callable[[], bool]] | None = None,
    evidence=None,
):
    """Read only canonical Opus packs and their manifests, skipping derived pcm16le/flac objects.

    Same sources and order as ``raw_audio_read.list_packs``: the shared archive, then committed regional packs.
    Both share ``budget`` and the object caps, and a failed read of either raises.

    With ``first``, (whether a pack of this time comes first, whether those are enough), the others are read only if they
    are not. A pack of an unknown time could belong to them, so then all are read at once.
    """
    bucket = get_private_cloud_sync_bucket()

    def run_all(tasks):
        return run_parallel_io(tasks, budget) if max_workers > 1 and len(tasks) > 1 else [task() for task in tasks]

    def listings(source, max_media, max_manifests):
        return [
            functools.partial(_list_bounded, source, f'raw-live/{uid}/{cid}/', max_media, budget),
            functools.partial(_list_bounded, source, f'audio-outbox/{uid}/{cid}/', max_manifests, budget),
        ]

    regional = raw_live_regional_bucket()
    tasks = listings(bucket, max_listed, max_listed)
    if regional:
        tasks.append(functools.partial(_committed_receipts, uid, cid, max_listed, budget))
    media, manifests, *index = run_all(tasks)
    opus_media = [item for item in media if not _is_non_opus_live_object(item)]
    if len(opus_media) > max_packs:
        raise ArtifactReadLimit('WAL packet diff pack count')
    packs = _shared_packs(uid, opus_media, manifests)
    receipts = index[0] if index else []
    if receipts:
        # List after the receipts, so that every committed object is already visible.
        found = run_all(
            listings(receipt_bucket(bucket, regional), max_listed - len(media), max_listed - len(manifests))
        )
        routed = _regional_packs(uid, cid, regional, receipts, *found)

        def recording(pack):
            return media_name(pack[0].name, uid), (pack[0].metadata or {}).get('sha256')

        # One recording kept in both archives counts once, at the committed copy that playback resolves its path to.
        held = {recording(pack) for pack in routed}
        packs = [pack for pack in packs if recording(pack) not in held] + routed
        if len(packs) > max_packs:
            raise ArtifactReadLimit('WAL packet diff pack count')

    def read(item, manifest, receipt):
        source = _regional_bucket(item) or bucket
        return _manifest(
            source, uid, cid, item, manifest, budget, strict_s1=strict_s1, receipt=receipt, evidence=evidence
        )

    runs = []

    def read_manifests(chosen):
        for (item, manifest, _), run in zip(chosen, run_all([functools.partial(read, *pack) for pack in chosen])):
            if not run:
                continue
            runs.append(run)
            if versions is not None:
                versions.append((item, manifest, run))

    spans = [span for item, _, _ in packs if (span := pack_span(item))]
    if first is None or len(spans) < len(packs):
        read_manifests(packs)
    else:
        comes_first, enough = first
        chosen = [comes_first(*span) for span in spans]
        read_manifests([pack for pack, now in zip(packs, chosen) if now])
        if not enough():
            read_manifests([pack for pack, now in zip(packs, chosen) if not now])
    return sorted(runs, key=lambda run: run[0].start), False


def read_manifest_inventory(uid, cid, check_alternate_sources, budget, *, versions=None, positions=False):
    bucket = get_private_cloud_sync_bucket()
    media = _page(bucket, f'raw-live/{uid}/{cid}/', MAX_PACKS, budget)
    if not media:
        return [], False
    manifests = _page(bucket, f'audio-outbox/{uid}/{cid}/', MAX_PACKS, budget)
    by_name = {}
    for manifest in manifests:
        name = manifest.name[len(f'audio-outbox/{uid}/') :].rsplit('/', 1)[0]
        if name in by_name:
            raise ValueError('conflicting live manifests')
        by_name[name] = manifest
    runs = []
    for item in media:
        manifest = by_name[media_name(item.name, uid)]
        run = _manifest(bucket, uid, cid, item, manifest, budget, positions=positions)
        if not run:
            continue
        runs.append(run)
        if versions is not None:
            versions.append((item, manifest, run))
    alternate = True
    if check_alternate_sources:
        prefix = f'chunks/{uid}/{cid}/'
        alternate = _has_chunks(bucket, prefix, budget)
        regional = derived_audio_bucket()
        if not alternate and regional and regional != bucket.name:
            alternate = _has_chunks(bucket.client.bucket(regional), prefix, budget)
    if not runs:
        return [], not alternate
    return sorted(runs, key=lambda run: run[0].start), not alternate


def admitted_positions(slices, ordered, budget, *, allow_chunk_windows=False):
    """``(run, packet)`` indexes of live packets inside the record jobs' admitted source slices.

    ``slices`` is the record intake's source attestation (``path``, ``generation``, ``first``,
    ``count`` in 16 kHz frames, plus ``bucket`` for a regional pack) or shadow-only ``chunk_window``
    entries (``start_tick``, ``end_tick`` in 48 kHz ticks); ``ordered`` is the inventory's ``(media, manifest, run)`` in run start
    order, the order ``read_manifest_inventory`` returns runs in. A packet the record trimmed or
    never admitted is outside every slice.
    """
    raw_spans: dict[tuple[str | None, str, int], list[tuple[int, int]]] = {}
    chunk_windows: list[tuple[int, int]] = []
    for entry in slices:
        kind = entry.get('kind', 'raw_live')
        if kind == 'raw_live':
            raw_spans.setdefault(slice_address(entry), []).append((entry['first'], entry['first'] + entry['count']))
        elif kind == 'chunk_window':
            if not allow_chunk_windows:
                raise ValueError('chunk_window slices require shadow mode')
            start_tick = entry['start_tick']
            end_tick = entry['end_tick']
            if type(start_tick) is not int or type(end_tick) is not int or start_tick >= end_tick:
                raise ValueError('invalid chunk_window slice')
            chunk_windows.append((start_tick, end_tick))
        else:
            raise ValueError('unknown slice kind')
    covered = set()
    for index, (obj, _, run) in enumerate(ordered):
        obj_spans = raw_spans.get(pack_address(obj), ())
        is_16k = (obj.metadata or {}).get('sample_rate') == '16000'
        # At 16 kHz the admitted PCM offsets count the same samples as the
        # packet frame table. Other rate/trim conventions stay ineligible for raw_live slices.
        offset = 0
        for pos, packet in enumerate(run):
            budget.timeout(2)
            in_raw = False
            if is_16k:
                if packet.ticks % 3:
                    raise ValueError('nonintegral live source coordinate')
                end = offset + packet.ticks // 3
                in_raw = any(lo <= offset and end <= hi for lo, hi in obj_spans)
                offset = end
            # 1-tick tolerance covers float64 ULP / JSON rounding between tick(capture_at)
            # + frame*3 and tick(frame['start']); Opus packets are >= 120 ticks.
            in_chunk = bool(chunk_windows) and any(
                lo - 1 <= packet.start and packet.start + packet.ticks <= hi + 1 for lo, hi in chunk_windows
            )
            if in_raw or in_chunk:
                covered.add((index, pos))
    return covered


def recheck_manifest_inventory(versions, budget):
    bucket = get_private_cloud_sync_bucket()
    for media, manifest, _ in versions:
        for obj in (media, manifest):
            if type(obj.metageneration) is not int or obj.metageneration <= 0:
                raise ValueError('live object metadata generation missing')
            budget.begin()
            (_regional_bucket(obj) or bucket).blob(obj.name).reload(
                if_generation_match=obj.generation,
                if_metageneration_match=obj.metageneration,
                timeout=budget.timeout(2),
                retry=None,
            )


def _same_sealed_capture(row: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    fields = (
        'status',
        'record_audio_closed',
        'record_audio_partial',
        'record_upload_failed',
        'record_upload_revision',
        'record_upload_sessions',
        'finished_at',
        'record_wal_handoff_present',
    )
    return (
        row.get('status') == 'completed'
        and row.get('record_audio_closed') is True
        and not row.get('record_audio_partial')
        and not row.get('record_upload_failed')
        and not row.get('record_upload_sessions')
        and not row.get('record_wal_handoff_present')
        and bool(row.get('finished_at'))
        and all(row.get(key) == current.get(key) for key in fields)
    )


def _bracketed_candidates(
    claim: Mapping[str, Any] | None,
    wal: list[Packet],
    runs: list[list[Packet]],
    matches: dict[int, tuple[int, int]],
) -> set[int]:
    if not claim or claim['frame_count'] != len(wal) or claim.get('codec') != 'opus' or not matches:
        return set()
    track = (claim['capture_root'], claim['clock_epoch'])
    first = claim['source_frame_start']
    observed = set()
    for run in runs:
        for packet in run:
            if packet.source is None or packet.source[:2] != track:
                return set()
            ordinal = packet.source[2]
            if ordinal in observed:
                return set()
            observed.add(ordinal)
    for index, (run, position) in matches.items():
        if runs[run][position].source != (*track, first + index):
            return set()
    # Bracket within this exact stream. Exclude any live source at a nominally
    # absent position, including a different packet with that same ordinal.
    return {index for index in range(min(matches) + 1, max(matches)) if first + index not in observed}


def _offset_bucket(value: int) -> str:
    if value < -5 * CLOCK_RATE:
        return 'lt_minus_5s'
    if value < -CLOCK_RATE // 4:
        return 'minus_5s_to_minus_250ms'
    if value <= CLOCK_RATE // 4:
        return 'within_250ms'
    if value <= 5 * CLOCK_RATE:
        return '250ms_to_5s'
    return 'gt_5s'


def _count(
    files: list[tuple[str, int, list[Packet]]],
    runs: list[list[Packet]],
    claims: Mapping[str, dict[str, Any]],
    check_bracketed_candidates: bool,
    budget: ArtifactReadBudget,
) -> tuple[Counter[tuple[str, str]], Counter[str]]:
    result: Counter[tuple[str, str]] = Counter()
    clock: Counter[str] = Counter()
    placements = index_live(runs, budget.timeout)
    for name, size, wal in files:
        budget.timeout(2)
        if not wal:
            result['ambiguous', 'bytes'] += size
            result['ambiguous', 'unknown_duration_files'] += 1
            continue
        matches = overlap(wal, runs, placements, budget.timeout)
        bracketed = _bracketed_candidates(claims.get(name), wal, runs, matches) if check_bracketed_candidates else set()
        if matches:
            index = min(matches)
            run, position = matches[index]
            clock[_offset_bucket(runs[run][position].start - wal[index].start)] += 1
        for index, packet in enumerate(wal):
            if index in matches:
                classification = 'duplicate'
            elif index in bracketed:
                # Client ordinal claims bind only the matching anchors. There
                # is no authenticated source position for the intervening WAL
                # packets, so they remain ambiguous even in a sealed record.
                classification = 'ambiguous_bracketed'
            else:
                classification = 'ambiguous'
            result[classification, 'bytes'] += packet.size + 4
            result[classification, 'ticks'] += packet.ticks
    return result, clock


async def observe(
    *,
    store: FirestoreStore,
    uid: str,
    cid: str,
    source: str,
    device: str | None,
    paths: Sequence[str],
    content_id: str,
    claims: Mapping[str, dict[str, Any]],
    status_code: int,
    has_jobs: bool,
) -> None:
    slot = slot_at(time.time())
    if slot is None or not content_id or not device:
        return
    if int(hashlib.sha256(content_id.encode()).hexdigest()[:12], 16) % 1000:
        return
    if not _try_process_slot(slot):
        attempts.labels('local_slot_miss', _REVISION).inc()
        return
    dispatch = 'refused' if status_code == 503 else 'accepted' if status_code in {200, 202} else 'other'
    budget = ArtifactReadBudget(time.monotonic() + ATTEMPT_SECONDS, MAX_MANIFEST_TOTAL, 14)
    reads = SampleReads(budget)
    try:
        async with asyncio.timeout(ATTEMPT_SECONDS):
            if not await run_blocking(db_executor, state.claim_slot, store, slot, budget):
                attempts.labels('contested_slot', _REVISION).inc()
                return
            attempts.labels('claimed_slot', _REVISION).inc()
            generation, row = await run_blocking(
                db_executor, state.authority, store, uid, cid, source, device, budget, reads
            )
            try:
                layout = await run_blocking(sync_executor, read_staged_packets, paths, budget)
            except OSError:
                attempts.labels('unreadable_staged', _REVISION).inc()
                return
            candidate = not has_jobs and _same_sealed_capture(row, row)
            try:
                runs, no_alternate = await run_blocking(
                    storage_executor, read_manifest_inventory, uid, cid, candidate, budget
                )
            except (InvalidTag, StructError):
                attempts.labels('unreadable_manifest', _REVISION).inc()
                runs, no_alternate = [], False
            except (ValueError, KeyError, TypeError, GoogleAPICallError, ArtifactReadLimit):
                attempts.labels('unproven_inventory', _REVISION).inc()
                runs, no_alternate = [], False
            _, current = await run_blocking(
                db_executor,
                state.authority,
                store,
                uid,
                cid,
                source,
                device,
                budget,
                reads,
                expected_generation=generation,
            )
            result, clock = await run_blocking(
                sync_executor,
                _count,
                layout,
                runs,
                claims,
                no_alternate and _same_sealed_capture(row, current),
                budget,
            )
            for (classification, unit), value in result.items():
                totals.labels(dispatch, classification, unit).inc(value)
            for label, count in clock.items():
                offsets.labels(label).inc(count)
            attempts.labels('counted', _REVISION).inc()
    except (BatchPrivacyBlocked, HandoffConflict):
        attempts.labels('authority_refused', _REVISION).inc()
    except (ArtifactReadLimit, TimeoutError):
        attempts.labels('limit', _REVISION).inc()
    except Exception:
        # No content, IDs or SDK messages enter sampling telemetry.
        attempts.labels('unavailable', _REVISION).inc()
    finally:
        io_work.labels('point_reads', _REVISION).inc(reads.issued)
        io_work.labels('gcs_requests', _REVISION).inc(budget.objects)
        io_work.labels('remote_bytes', _REVISION).inc(budget.received_bytes)
