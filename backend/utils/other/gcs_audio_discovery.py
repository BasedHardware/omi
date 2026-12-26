"""Conversation-scoped GCS discovery for encoded chunks and raw playback coverage."""

from datetime import datetime
from itertools import chain, count
import time
from typing import Any

from config import audio_archive
from config.refactor_modes import default_on
from database.audio_chunk_metadata import audio_chunk_entry
from utils.other.audio_frame_table import append_projection_entries
from utils.other.gcs_read_reuse import (
    WAVE1_EVENTS,
    avoided,
    completed_listing,
    discovery_fields,
    remember_chunk_metadata,
)
from utils.other.playback_identity import source_fingerprint
from utils.other.raw_audio_read import finish_audio_listing, raw_chunks_for_listing

_LIST_REUSE_FLAG_KEY = 'PLAYBACK_GCS_LIST_REUSE_ENABLED'
_DERIVED_SKIP_FLAG_KEY = 'PLAYBACK_GCS_DERIVED_LIST_SKIP_ENABLED'


def list_chunk_inventory(
    client,
    primary_bucket,
    regional,
    uid,
    conversation_id,
    *,
    timeout,
    retry,
    deadline,
    max_count,
    source_identity,
    require_archive,
    include_raw,
    include_archive,
    source_metadata,
    raw_memo,
    listing_memo,
    strict_refresh,
    playback_sources,
    list_raw,
    strict_raw=False,
    skipped=None,
    raw_gaps=None,
) -> list[dict[str, Any]]:
    bucket = client.bucket(primary_bucket)
    prefix = f'chunks/{uid}/{conversation_id}/'
    has_derived = bool(regional and regional != primary_bucket)
    bounded_or_strict = strict_refresh or include_raw or require_archive or deadline is not None
    memo = None if bounded_or_strict else raw_memo
    list_memo = listing_memo or memo if not bounded_or_strict and default_on(_LIST_REUSE_FLAG_KEY) else None
    kwargs = {} if timeout is None else {'timeout': timeout, 'retry': retry, 'page_size': 1000}
    kwargs.update(discovery_fields())
    bounds = (timeout, max_count)
    # Custom retry policies and deadlines belong to the live call that supplied them.
    if timeout is not None:
        list_memo = None
    blobs = completed_listing(bucket, uid, conversation_id, prefix, bounds=bounds, kwargs=kwargs, memo=list_memo)
    derived_blobs = (
        completed_listing(
            client.bucket(regional), uid, conversation_id, prefix, bounds=bounds, kwargs=kwargs, memo=list_memo
        )
        if has_derived
        else ()
    )

    chunks: list[dict[str, Any]] = []
    probe_primary = (
        has_derived
        and not bounded_or_strict
        and source_identity
        and timeout is None
        and playback_sources is not None
        and bool(playback_sources)
        and all(source.get('source_fingerprint') for source in playback_sources)
        and default_on(_DERIVED_SKIP_FLAG_KEY)
    )
    remember_metadata = memo is not None and default_on('PRIVATE_SYNC_VERIFIED_METADATA_REUSE_ENABLED')
    pending_metadata = []
    indices = count()

    def collect(rows):
        for blob, expires in rows:
            index = next(indices)
            if max_count is not None and index >= max_count:
                raise TimeoutError('speaker audio listing budget exhausted')
            if deadline is not None and (time.monotonic() >= deadline or index >= 10000):
                raise TimeoutError('speaker audio listing budget exhausted')
            entry = audio_chunk_entry(blob, source_identity=source_identity, primary_bucket=primary_bucket)
            if entry is None:
                if skipped is not None:
                    skipped.append({'reason': 'name'})
            else:
                if skipped is not None:
                    entry['record_sample_rate'] = (blob.metadata or {}).get('record_sample_rate')
                if source_metadata and hasattr(blob, 'metadata'):
                    entry['metadata'] = dict(blob.metadata or {})
                    entry['metageneration'] = getattr(blob, 'metageneration', None)
                    if isinstance(created := getattr(blob, 'time_created', None), datetime):
                        entry['created_at'] = created.timestamp()
                    if require_archive:
                        entry['source_metadata_reuse'] = True
                        entry['storage_class'] = getattr(blob, 'storage_class', None)
                append_projection_entries(
                    chunks, bucket, blob, uid, entry, deadline, max_count, include_raw, memo=memo, skipped=skipped
                )
                if remember_metadata and 'bucket' not in entry and len(pending_metadata) < 1024:
                    pending_metadata.append((blob, expires))

    archive_complete = True

    def archive_failed():
        nonlocal archive_complete
        archive_complete = False

    def raw_inventory():
        return raw_chunks_for_listing(
            bucket,
            uid,
            conversation_id,
            chunks,
            include_raw=include_raw,
            enabled=include_raw
            or skipped is not None
            or (include_archive and audio_archive.admitted(uid, 'READ') and timeout is None and deadline is None),
            timeout=timeout,
            deadline=deadline,
            max_count=max_count,
            require_archive=require_archive,
            list_raw=list_raw,
            source_metadata=source_metadata and default_on('BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED'),
            memo=None if strict_refresh else raw_memo,
            on_archive_error=archive_failed,
            strict_raw=strict_raw,
            skipped=skipped,
            raw_gaps=raw_gaps,
        )

    collect(blobs if probe_primary else chain(blobs, derived_blobs))
    result = None
    if probe_primary:
        # The stamped artifact must match every selected object on the primary
        # route. Final publication still validates against live full discovery.
        primary = finish_audio_listing([dict(c) for c in chunks], [], source_identity)
        if _matches_playback_inventory(playback_sources, primary):
            primary = finish_audio_listing([dict(c) for c in chunks], raw_inventory(), source_identity)
            if archive_complete and _matches_playback_inventory(playback_sources, primary):
                avoided('playback_derived', 'list')
                result = primary
        if result is None:
            WAVE1_EVENTS.labels('playback_derived', 'fallback').inc()
            collect(derived_blobs)
    if result is None:
        if has_derived:
            chunks = list({(item['path'], item.get('raw_offset_samples')): item for item in chunks}.values())
        result = finish_audio_listing(chunks, raw_inventory() if archive_complete else [], source_identity)
    for blob, expires in pending_metadata:
        remember_chunk_metadata(memo, primary_bucket, uid, blob, expires)
    return result


def _matches_playback_inventory(sources, chunks):
    for source in sources:
        timestamps = set(source['chunk_timestamps'])
        selected = [chunk for chunk in chunks if chunk['timestamp'] in timestamps]
        if source_fingerprint(selected) != source['source_fingerprint']:
            return False
    return True
