"""Accept audio refused only for a changed phone id, when the server has nothing for that time (SCA-9435).

A phone's device id can change on an app re-sign or OS update. Its older recordings are then refused for good,
even when the server never received that audio. Such a file becomes a conversation of its own at its recorded time,
exactly as a file sent without a recording does. The original recording is never changed.

Every doubt keeps today's refusal, so the phone keeps its copy.
"""

import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple

from google.cloud import firestore
from prometheus_client import Counter

from config.missing_audio import daily_seconds, selected
from config.record_wal_storage import canonical_archive_buckets
from database import _client, missing_audio as db
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from utils.batch_pipeline import go_session
from utils.batch_pipeline.record_wal_device_shadow import same_platform
from utils.batch_pipeline.record_wal_handoff import inspect_files
from utils.other import storage
from utils.sync import legacy_dark

logger = logging.getLogger(__name__)

RESULTS = Counter(
    'omi_sync_missing_audio_total',
    'Uploads refused only for a changed phone id: accepted, or why the refusal stays',
    ['result'],
)
SECONDS = Counter(
    'omi_sync_missing_audio_seconds_total', 'Audio seconds accepted because the server had nothing for them'
)
REASONS = (
    'accepted',
    'repeat',
    'off',
    'unsupported',
    'privacy',
    'recording',
    'open',
    'inside',
    'other_recording',
    'deleted_recording',
    'held',
    'daily_limit',
    'error',
)
for _reason in REASONS:
    RESULTS.labels(_reason)

# Live audio can still be on its way to storage after a recording closes. The phone keeps retrying meanwhile.
SETTLED = 6 * 3600.0
MAX_SPAN = 6 * 3600.0
# Two recordings of one phone can share a frame or two at their edge.
EDGE = 0.5
CLOCK = timedelta(minutes=5)
# Deletions recorded before 2026-12-23 carry only a creation time, up to 28 minutes after the start.
CREATED_AFTER_START = timedelta(hours=1)
# No recording runs longer than this, so a deletion that began earlier cannot have held the audio.
LONGEST_RECORDING = timedelta(hours=24)
HOUR = 3600
# An encoded chunk without a recorded length. No writer stores a longer one.
UNKNOWN_CHUNK = 120.0


class Refused(Exception):
    """The refusal stays. ``args[0]`` is the counted reason."""


class Span(NamedTuple):
    start: float
    end: float

    def overlap(self, start: float, end: float) -> float:
        return min(self.end, end) - max(self.start, start)


def _spans(paths: Any) -> list[Span]:
    files = inspect_files(paths)
    if not files:
        raise Refused('unsupported')
    spans = [
        Span(entry['capture_start'], entry['capture_start'] + entry['sample_count'] / entry['sample_rate'])
        for entry in files
    ]
    if max(s.end for s in spans) - min(s.start for s in spans) > MAX_SPAN:
        raise Refused('unsupported')
    return spans


def _time(value: Any) -> float | None:
    return value.timestamp() if isinstance(value, datetime) and value.tzinfo is not None else None


def _check_recording(row: dict, user: dict, source: str, device: str, spans: list[Span], now: datetime) -> None:
    """The phone id is the only thing wrong with this upload, and nothing more is on its way."""
    # Cloud sync must be on now, and must have been on when this was recorded: the live server marked the recording
    # so, or the account never set the choice. A wrong "off" on the recording refuses too, and the phone keeps it.
    chosen = user.get('private_cloud_sync_enabled') is not None
    if account_recording_policy_denies(user) or (chosen and row.get('private_cloud_sync_enabled') is not True):
        raise Refused('privacy')
    if (
        not row
        or row.get('record_lane_owner') != 'batch_live_v1'
        or row.get('source') != source
        or not same_platform(row.get('client_device_id'), device)
        or any(
            row.get(key)
            for key in (
                'deleted',
                'deleted_spans',
                'sync_merged_into',
                'uses_custom_stt',
                'record_audio_removal_pending',
            )
        )
    ):
        raise Refused('recording')
    finished = _time(row.get('finished_at'))
    if row.get('record_audio_closed') is not True or finished is None or now.timestamp() - finished < SETTLED:
        raise Refused('open')
    # Audio inside the recording would be written into its transcript instead of becoming its own conversation.
    started = _time(row.get('started_at'))
    if started is None or any(span.overlap(started, finished) > 0 for span in spans):
        raise Refused('inside')


def _check_recordings(found: Any, conversation_id: str, spans: list[Span]) -> None:
    """No other recording of the account, whatever its session or state, may have held any of this time."""
    if len(found) > db.MAX_RECORDINGS:
        raise Refused('other_recording')
    for found_id, row in found:
        # A v3 card repeats the time of the recordings it was built from, and those are listed too.
        if found_id == conversation_id or row.get('v3_derived'):
            continue
        start, end = _time(row.get('started_at')), _time(row.get('finished_at'))
        if start is None or end is None or any(span.overlap(start, end) > EDGE for span in spans):
            raise Refused('other_recording')


def _check_deletions(found: Any, first: datetime, last: datetime) -> None:
    """A deletion keeps no end time, so one that began in the day before this audio ended may have held it."""
    if len(found) > db.MAX_DELETIONS:
        raise Refused('deleted_recording')
    for deletion in found:
        started, created = deletion.get('started_at'), deletion.get('created_at')
        known, slack = (started, CLOCK) if started is not None else (created, CREATED_AFTER_START)
        # A merged recording's own start says nothing about the ones merged into it.
        if (
            deletion.get('has_merged_sources')
            or _time(known) is None
            or first - LONGEST_RECORDING <= known <= last + slack
        ):
            raise Refused('deleted_recording')


def _stored_span(blob: Any) -> Span | None:
    """The time one stored object covers, or None when it does not say."""
    metadata = blob.metadata or {}
    try:
        if metadata.get('capture_start'):
            span = Span(float(metadata['capture_start']), float(metadata['capture_end']))
        else:
            name = blob.name.rsplit('/', 1)[-1]
            if ranged := re.match(r'(\d{9,}\.?\d*)-(\d{9,}\.?\d*)', name):
                span = Span(float(ranged[1]), float(ranged[2].rstrip('.')))
            else:
                start = float(re.match(r'\d{9,}(?:\.\d+)?', name)[0])  # type: ignore[index]
                samples = float(metadata.get('v2_samples') or 0)
                rate = float(metadata.get('v2_sample_rate') or 16000)
                span = Span(start, start + (samples / rate if samples else UNKNOWN_CHUNK))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    return span if math.isfinite(span.start) and math.isfinite(span.end) else None


def _check_storage(uid: str, spans: list[Span]) -> None:
    """Nothing is stored for this time under any recording, including one whose row is gone."""
    first, last = min(s.start for s in spans), max(s.end for s in spans)

    def names(unit: int) -> str:
        return ','.join(str(n) for n in range(int(first // unit) - 1, int(last // unit) + 1))

    globs = (
        (f'raw-live/{uid}/', f'raw-live/{uid}/*/{{{names(HOUR)}}}/**'),
        (f'chunks/{uid}/', f'chunks/{uid}/*/{{{names(1000)}}}*'),
    )
    client = storage.get_private_cloud_sync_bucket().client
    for bucket in canonical_archive_buckets():
        for prefix, glob in globs:
            for blob in client.list_blobs(
                bucket, prefix=prefix, match_glob=glob, timeout=10, fields='nextPageToken,items(name,metadata)'
            ):
                stored = _stored_span(blob)
                if stored is None or any(span.overlap(stored.start, stored.end) > EDGE for span in spans):
                    raise Refused('held')


def _decide(uid: str, conversation_id: str, source: str, device: str, paths: Any) -> float:
    try:
        spans = _spans(paths)
    except (OSError, ValueError):
        raise Refused('unsupported') from None
    first = datetime.fromtimestamp(min(s.start for s in spans), timezone.utc)
    last = datetime.fromtimestamp(max(s.end for s in spans), timezone.utc)
    client = _client.get_firestore_client()
    user_ref = client.collection('users').document(uid)

    @firestore.transactional
    def read(tx: Any) -> None:
        snapshots: dict[str, Any] = {}
        assert_batch_write_allowed(client, tx, uid, conversation_ids=[conversation_id], snapshots=snapshots, live=True)
        row = (snapshots.get('conversations') or {}).get(conversation_id) or {}
        _check_recording(row, snapshots.get('user') or {}, source, device, spans, datetime.now(timezone.utc))
        _check_recordings(db.overlapping_recordings(tx, user_ref, first, last), conversation_id, spans)
        # A recording deleted before this audio was captured cannot have held it.
        _check_deletions(db.deletions_since(tx, user_ref, first - CLOCK), first, last)

    try:
        read(client.transaction())
    except BatchPrivacyBlocked:
        raise Refused('privacy') from None
    _check_storage(uid, spans)
    seconds = sum(span.end - span.start for span in spans)
    if not db.take_daily_seconds(seconds, daily_seconds()):
        raise Refused('daily_limit')
    return seconds


def _already_accepted(uid: str, content_id: str, go_epoch: int | None) -> bool:
    """These exact files were taken before, so a retry must reach their receipt. Its own audio is stored by now."""
    if go_epoch is not None:
        return go_session.committed_receipt(uid, go_epoch, content_id) is not None
    return bool(legacy_dark.read_ledger_row(uid, content_id))


def accept(
    uid: str,
    conversation_id: str,
    source: str,
    device: str | None,
    paths: Any,
    *,
    content_id: str,
    go_epoch: int | None = None,
) -> bool:
    """Whether this refused upload may be sent through as audio of its own. Never raises."""
    try:
        if not device:
            raise Refused('recording')
        if not selected(uid):
            raise Refused('off')
        if _already_accepted(uid, content_id, go_epoch):
            RESULTS.labels('repeat').inc()
            return True
        SECONDS.inc(_decide(uid, conversation_id, source, device, paths))
        result = 'accepted'
    except Refused as refusal:
        result = refusal.args[0]
    except Exception as error:
        logger.warning('event=missing_audio result=error exception_type=%s', type(error).__name__)
        result = 'error'
    RESULTS.labels(result).inc()
    return result == 'accepted'
