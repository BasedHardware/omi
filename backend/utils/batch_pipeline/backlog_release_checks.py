"""What an account's held speech must pass before the backlog gate commits it.

The gate document says which accounts and how fast. This module picks the piece: the next one of the
account that passes every check, in capture order. A piece that fails one is passed over and stays exactly as
it was: held, with its stored input untouched. One refused for a reason that can end by itself is looked at again.
A check that cannot be read refuses, and nothing is passed over.

The account, its legal hold, its recordings, its deletions and the stored input are read outside the merge
transaction, seconds before the commit at most: a change in that moment is not seen. The gate, the exclusion list,
the account's deletion and the deletion of the piece's own conversation are read inside it.
"""

import hashlib
import json
import math
import re
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, cast
from urllib.parse import urlsplit

from prometheus_client import Counter

from database import backlog_release_reads
from database._client import get_data_plane_firestore_client
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.backlog_release_reads import READ_TIMEOUT_SECONDS
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_policy import check_unit_privacy
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_provider_dispatch import DispatchBlocked, check_dispatch
from database.sync_capture_clock import account_created_at
from models.playback_spans import InvalidPackedSpans, unpack_audio_file
from models.pre_pairing_quarantine import utc_datetime
from utils.batch_pipeline.contracts import WorkItem
from utils.conversations.pre_pairing_quarantine import earliest_pendant_paired_at
from utils.observability.reasons import DispatchRefusalReason
from utils.other.local_storage import create_storage_client

PASSED_OVER = Counter('omi_batch_pipeline_backlog_passed_over_total', 'Held pieces a release left held', ['reason'])

FIELD = 'backlog_release'  # Progress of this account's release, on its owner row.
PIECES_PER_TRANSACTION = 5
TRANSACTIONS_PER_COMMIT = 4  # A commit call goes on past this many pages of refused pieces, then waits for the next.
# Pieces uploaded in the last three days are not backlog: they keep today's path. Older ones are also what
# ``late_period`` bills to their capture month and keeps out of the live fair-use windows.
MIN_WAIT_SECONDS = 72 * 3600

# Reasons that can end by themselves. Such a piece is judged again in a later pass, once the queue has been walked
# to its end: a recent one when its three days are over, the others a day later.
TEMPORARY = frozenset({'recent', 'not_ready', 'order', 'engine', 'allowance', 'privacy', 'damaged'})
LOOK_AGAIN_SECONDS = 24 * 3600
# Released pieces that may not be in a conversation yet. ``projection_refusal`` stops before there are more.
SPANS_KEPT = 32

EXCLUSIONS = 'exclusions'
EXCLUSIONS_MAX_AGE_SECONDS = 24 * 3600
MAX_EXCLUDED = 2_000

# A piece is already recorded when more than a tenth of its time, or more than two seconds of it, is in
# another recording of the same source and the same device. Two phones can record the same minutes in
# different rooms, so another device's audio does not count; an unknown device does. The same words as the
# Go side's rule (backend-go sessionstore/recorded.go).
REPEAT_SHARE, REPEAT_SECONDS = 0.1, 2.0
LONGEST_RECORDING_SECONDS = 12 * 3600
MAX_RECORDINGS_READ = 200
FIRST_RECORDINGS_READ = 20
# A deletion erases the recording and leaves a marker with its times. Speech from before the first markers
# (October 9, 2026) may have been deleted without a trace.
DELETION_MARKERS_SINCE = datetime(2026, 10, 10, tzinfo=timezone.utc).timestamp()
MAX_DELETIONS_READ = 2_000
CLOCK_SKEW_SECONDS = 300
# Audio of these sources never waits on a wearable, so there is no first connection to compare with.
NO_WEARABLE = frozenset({'phone', 'desktop'})


def piece_key(job: dict) -> str:
    """``sha256(["owner", "piece", generation])`` of the stored input: how one file is named on the exclusion list."""
    uri = urlsplit(str(job.get('audio_uri') or ''))
    # Input staged by the Go engine is ``<piece>/audio``; Python's own is ``<piece>.enc``.
    parts = uri.path.rsplit('/', 2)
    piece = parts[-2] if parts[-1] == 'audio' else job['segment_id']
    generation = int(uri.fragment) if uri.fragment.isdigit() else 0
    return hashlib.sha256(json.dumps([job['owner_id'], piece, generation], separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True)
class Exclusions:
    """Accounts and single files that are never released. Optional; one that is written is at most a day old."""

    owner_keys: frozenset[str]
    piece_keys: frozenset[str]

    @classmethod
    def parse(cls, row: dict | None, now: float) -> 'Exclusions | None':
        if not row or set(row) != {'schema_version', 'owner_keys', 'piece_keys', 'updated_at'}:
            return None
        if type(row['schema_version']) is not int or row['schema_version'] != 1:
            return None
        stamp = row['updated_at']
        if type(stamp) not in (int, float) or not 0 <= now - stamp < EXCLUSIONS_MAX_AGE_SECONDS:
            return None
        for keys in (row['owner_keys'], row['piece_keys']):
            if (
                not isinstance(keys, list)
                or len(keys) > MAX_EXCLUDED
                or not all(isinstance(key, str) and re.fullmatch('[0-9a-f]{64}', key) for key in keys)
            ):
                return None
        return cls(frozenset(row['owner_keys']), frozenset(row['piece_keys']))


MALFORMED = (AttributeError, IndexError, KeyError, TypeError, ValueError)
_lookups = ThreadPoolExecutor(max_workers=2, thread_name_prefix='backlog-account')


class LiveFacts:
    """One bounded attempt per read, outside the merge transaction. Any error reaches the caller."""

    def __init__(self, *, firestore_client: Any = None, storage_client: Any = None):
        self._firestore, self._storage = firestore_client, storage_client

    @property
    def client(self) -> Any:
        return self._firestore if self._firestore is not None else get_data_plane_firestore_client()

    def _document(self, collection: str, uid: str) -> Any:
        return self.client.collection(collection).document(uid).get(timeout=READ_TIMEOUT_SECONDS, retry=None)

    def user(self, uid: str) -> dict | None:
        row = self._document('users', uid)
        return (row.to_dict() or {}) if row.exists else None

    def deleting(self, uid: str) -> bool:
        marker = self._document('account_deletions', uid)
        status = (marker.to_dict() or {}).get('wipe_status') if marker.exists else None
        return account_deletion_marker_blocks_access(marker_exists=marker.exists, raw_status=status)

    def legal_hold(self, uid: str) -> bool:
        # Read here: the batch worker does not import database.legal_holds, which reaches Cloud Tasks. Anything
        # but a plain "not active" is a hold.
        hold = self._document('legal_holds', uid)
        return hold.exists and (hold.to_dict() or {}).get('active') is not False

    def account_created(self, uid: str) -> float:
        # Firebase Auth takes no timeout per call.
        return _lookups.submit(account_created_at, uid).result(timeout=READ_TIMEOUT_SECONDS)

    def input_refusal(self, uri: str) -> str | None:
        """A temporary or event-based hold on the stored input, whoever placed it, or no input at all."""
        parsed = urlsplit(uri)
        if parsed.scheme != 'gs' or not parsed.netloc:
            return 'no_input'
        if self._storage is None:
            self._storage = create_storage_client()
        bucket = cast(Any, self._storage).bucket(parsed.netloc)
        blob = bucket.get_blob(parsed.path[1:], timeout=READ_TIMEOUT_SECONDS, retry=None)
        if blob is None:
            return 'no_input'
        return 'hold' if blob.temporary_hold or blob.event_based_hold else None

    def deleted_time(self, job: dict) -> str | None:
        """The vendor's own question before it sends a piece: is all of its time still wanted by the owner?"""
        try:
            check_dispatch(self.client, WorkItem.from_dict(job), job)
        except DispatchBlocked as blocked:
            if blocked.outcome != DispatchRefusalReason.UNAVAILABLE:
                return 'deletion'
            if blocked.__cause__ is not None and not isinstance(blocked.__cause__, MALFORMED):
                raise  # A failed read. Anything else is this piece's own rows: broken links or unusable fields.
            return 'privacy'
        return None

    def deletions(self, uid: str, limit: int) -> list[dict]:
        return backlog_release_reads.deletion_markers(self.client, uid, limit)

    def recordings(self, uid: str, start: float, end: float, limit: int) -> list[dict]:
        left, right = (datetime.fromtimestamp(at, timezone.utc) for at in (start, end))
        return backlog_release_reads.recordings_started_between(self.client, uid, left, right, limit)

    def first_recordings(self, uid: str, limit: int) -> list[dict]:
        return backlog_release_reads.first_recordings(self.client, uid, limit)


def _epoch(value: Any) -> float | None:
    moment = utc_datetime(value)
    return moment.timestamp() if moment is not None else None


def _binding(job: dict) -> dict:
    return job.get('projection_binding') or {}


def _source(row: dict) -> str:
    return row.get('source') or 'omi'


def _same_device(one: dict, other: dict) -> bool:
    """Of the same source, and not of two known different devices: an unknown one may be either."""
    ours, theirs = one.get('client_device_id'), other.get('client_device_id')
    return _source(one) == _source(other) and (not ours or not theirs or ours == theirs)


def account_refusal(facts: Any, uid: str, owner_key: str, user: dict | None, listed: Exclusions) -> str | None:
    if owner_key in listed.owner_keys:
        return 'excluded'
    if user is None or facts.deleting(uid):
        return 'deletion'
    if facts.legal_hold(uid):
        return 'hold'
    return 'sync_off' if account_recording_policy_denies(user) else None


def before_connection(facts: Any, uid: str, user: dict, created: float, job: dict) -> bool:
    """Whether the piece may hold sound from before this owner first connected the wearable.

    A wearable that never met a phone has no clock, so an estimated time proves nothing. A dated piece is the
    owner's once their pairing was recorded, or once an earlier dated recording of the same source exists:
    accounts from before pairing was recorded carry the day of an app update instead.
    """
    captured = job['capture_at']
    if job.get('capture_time_trust') == 'untrusted' or job.get('capture_clock_reset') or captured < created:
        return True
    source = _source(_binding(job))
    if source in NO_WEARABLE:
        return False
    first_seen = _epoch(user.get('first_pairing_seen_at'))
    if first_seen is not None:
        return captured < first_seen
    paired = earliest_pendant_paired_at(user)
    if paired is not None and captured >= paired.timestamp():
        return False
    return not any(
        _source(row) == source
        and row.get('capture_time_trust') != 'untrusted'
        and created <= (_epoch(row.get('started_at')) or 0) < captured
        for row in facts.first_recordings(uid, FIRST_RECORDINGS_READ)
    )


def _spans(row: dict) -> Iterable[tuple[float, float]]:
    """The stored audio's exact spans, or the whole recording when any of its files has none."""
    files = [unpack_audio_file(f, count_damage=not row.get('deleted')) for f in row.get('audio_files') or []]
    if files and all(audio.get('chunk_spans') for audio in files):
        return [(span['start'], span['end']) for audio in files for span in audio['chunk_spans']]
    started = _epoch(row.get('started_at'))
    finished = _epoch(row.get('finished_at'))
    return [(started if started is not None else -math.inf, finished if finished is not None else math.inf)]


def covered_seconds(start: float, end: float, spans: Iterable[tuple[float, float]]) -> float:
    total, at = 0.0, start
    for left, right in sorted(spans):
        left, right = max(left, at), min(right, end)
        if right > left:
            total, at = total + right - left, right
    return total


def repeats(start: float, end: float, spans: Iterable[tuple[float, float]]) -> bool:
    covered = covered_seconds(start, end, spans)
    return covered > REPEAT_SECONDS or covered > REPEAT_SHARE * (end - start)


def already_recorded(facts: Any, uid: str, job: dict) -> bool | None:
    """None leaves an overlapping piece due until its damaged recording is repaired."""
    binding, start = _binding(job), job['capture_at']
    end = start + job['duration_seconds']
    rows = facts.recordings(uid, start - LONGEST_RECORDING_SECONDS, end, MAX_RECORDINGS_READ)
    if len(rows) >= MAX_RECORDINGS_READ:
        return True  # Not every recording was read.
    own = {job.get('conversation_id'), binding.get('target_conversation_id')}
    spans = []
    for row in rows:
        # Derived cards repeat the recordings on this page.
        if row['id'] in own or row.get('v3_derived') or not _same_device(binding, row):
            continue
        try:
            spans.extend(_spans(row))
        except InvalidPackedSpans:
            left = _epoch(row.get('started_at'))
            finish = _epoch(row.get('finished_at'))
            right = max(finish or 0, _epoch(row.get('server_batch_audio_end')) or 0)
            if right <= (left or 0):
                right = left + LONGEST_RECORDING_SECONDS if left is not None else math.inf
            # Like sessionstore, include late keys plus a minute, and any longer projected extent.
            for file in row.get('audio_files') or ():
                keys = file.get('chunk_timestamps')
                first = _epoch(file.get('started_at'))
                has_key = False
                for key in keys if isinstance(keys, list) else ():
                    if (at := _epoch(key)) is not None:
                        has_key = True
                        left = min(left, at) if left is not None else at
                        right = max(right, at + 60)
                        first = min(first, at) if first is not None else at
                duration = file.get('duration')
                if (
                    first is not None
                    and isinstance(duration, (int, float))
                    and math.isfinite(duration)
                    and duration > 0
                ):
                    left = min(left, first) if left is not None else first
                    right = max(right, first + duration)
                elif not has_key and finish is not None:
                    right = max(right, finish + 60)
            if (left is None or left < end) and start < right:
                return None
    return repeats(start, end, spans)


def may_have_held(marker: dict, start: float, end: float) -> bool:
    """Whether the deleted conversation behind this marker may have held speech of ``[start, end]``.

    A marker says when the conversation was deleted and, at best, when it started. It never says when it ended or
    on which device, and a merged one held recordings from other times. What the marker cannot rule out counts.
    """
    deleted, started = _epoch(marker.get('deleted_at')), _epoch(marker.get('started_at'))
    if deleted is not None and deleted + CLOCK_SKEW_SECONDS <= start:
        return False  # Deleted before this was said.
    if started is None or marker.get('has_merged_sources'):
        # Not ``created_at`` instead: one conversation in a hundred was created over an hour after it started.
        return True
    # The first stored audio can move a live start later than the creation.
    created = _epoch(marker.get('created_at'))
    earliest = min(started, created) if created is not None else started
    return earliest <= end and started >= start - LONGEST_RECORDING_SECONDS


def deleted(markers: list[dict], job: dict) -> bool:
    start, end = job['capture_at'], job['capture_at'] + job['duration_seconds']
    if start < DELETION_MARKERS_SINCE or len(markers) >= MAX_DELETIONS_READ:
        return True  # No marker could tell, or not every one was read.
    return any(may_have_held(marker, start, end) for marker in markers)


def piece_refusal(
    facts: Any, uid: str, user: dict, created: float, job: dict, listed: Exclusions, markers: list[dict]
) -> str | None:
    if piece_key(job) in listed.piece_keys:
        return 'excluded'
    if _binding(job).get('private_cloud_sync_enabled') is not True:
        return 'sync_off'
    if before_connection(facts, uid, user, created, job):
        return 'before_connection'
    if deleted(markers, job):
        return 'deletion'
    if refusal := facts.deleted_time(job):
        return refusal
    if refusal := facts.input_refusal(job.get('audio_uri') or ''):
        return refusal
    recorded = already_recorded(facts, uid, job)
    if recorded is None:
        return 'damaged'
    if recorded:
        return 'recorded'
    # Again, and last: a delete writes its marker before the recording goes. One that lands during these checks
    # is missing from the first read and its recording from the one above, but its marker is here.
    return 'deletion' if deleted(facts.deletions(uid, MAX_DELETIONS_READ), job) else None


def queued_behind(owner: dict, job: dict) -> bool:
    """A piece that was already backlog when this account's release began: it leaves only through these checks.

    One uploaded in the three days before that keeps plain order, as does one the monthly allowance parked: that
    leaves when the allowance does.
    """
    started = (owner.get(FIELD) or {}).get('started_at')
    enqueued = job.get('enqueued_at')
    return (
        started is not None
        and job.get('fresh_capture') is not True
        and not job.get('idle_backlog')
        and (enqueued is None or enqueued <= started - MIN_WAIT_SECONDS)
    )


# A refusal of the whole account, or one that says nothing about the piece: it stops the release.
_ACCOUNT_REASONS = frozenset(
    {
        BatchPrivacyReason.ACCOUNT_DELETED,
        BatchPrivacyReason.ACCOUNT_MISSING,
        BatchPrivacyReason.DATA_PROTECTION_CHANGED,
        BatchPrivacyReason.UNKNOWN,
    }
)


def _privacy_refusal(tx: Any, job: dict) -> str | None:
    try:
        check_unit_privacy(tx, job)
    except BatchPrivacyBlocked as error:
        if error.reason in _ACCOUNT_REASONS:
            raise
        gone = (BatchPrivacyReason.CONVERSATION_DELETED, BatchPrivacyReason.OWNER_CANCELLED)
        return 'deletion' if error.reason in gone else 'privacy'
    return None


def _ready(job: dict) -> bool:
    return (
        job.get('state') == 'result_ready'
        and job.get('fresh_capture') is not True
        and not job.get('shadow')
        and not job.get('source_alias_fallback')
    )


def _well_formed(job: dict) -> bool:
    try:
        WorkItem.from_dict(job)
        piece_key(job)
    except MALFORMED:
        return False
    return isinstance(job.get('projection_binding') or {}, dict)


def _early_refusal(tx: Any, job: dict, now: float, spans: list[dict], placement: Any, beyond_reach: Any) -> str | None:
    """What the queue itself says about the piece, before anything of the account is read for it."""
    if not _ready(job):
        return 'not_ready'
    if not _well_formed(job):
        return 'malformed'
    enqueued = job.get('enqueued_at')
    if enqueued is None or now - enqueued < MIN_WAIT_SECONDS:
        return 'recent'
    if beyond_reach(job, now):
        return 'reach'
    if job.get('idle_backlog'):
        return 'allowance'  # Parked until the owner's allowance renews; that path releases it.
    if _binding(job).get('is_locked'):
        return 'locked'
    if reason := placement(job) or _privacy_refusal(tx, job):
        return reason
    # Released just before, and perhaps not written to a conversation yet.
    heard = [(span['start'], span['end']) for span in spans if _same_device(_binding(job), span)]
    return 'recorded' if repeats(job['capture_at'], job['capture_at'] + job['duration_seconds'], heard) else None


def next_piece(
    tx: Any,
    owner: dict,
    owner_key: str,
    owner_id: str,
    now: float,
    facts: Any,
    *,
    placement: Callable[[dict], str | None],
    beyond_reach: Callable[[dict, float], bool],
) -> tuple[dict | None, str | None]:
    """The next piece to release, or why there is none. Keeps the progress on ``owner``; the caller stores it.

    ``passed_over`` means there is more to look at, and the next call goes on from there. ``placement`` says why
    the piece cannot take the next place in the owner's log.
    """
    progress: dict[str, Any] = {
        'started_at': now,
        'after': None,
        'again': None,
        'released': 0,
        'spans': [],
        **(owner.get(FIELD) or {}),
    }
    # Only a document that does not exist means nothing is excluded. One that exists must be valid.
    row = tx.get_existing('backlog_release', EXCLUSIONS)
    listed = Exclusions(frozenset(), frozenset()) if row is None else Exclusions.parse(row, now)
    if listed is None:
        return None, 'exclusions'
    after, again = progress['after'], progress['again']
    page = tx.pending_page(owner_key, PIECES_PER_TRANSACTION, after=(after['at'], after['id']) if after else None)
    if not page:
        if again is None or now < again['at']:
            return None, 'done'
        progress.update(after=again['after'], again=None)
        owner[FIELD] = progress
        return None, 'passed_over'
    user = facts.user(owner_id)
    reason = account_refusal(facts, owner_id, owner_key, user, listed)
    if reason or user is None:
        return None, reason
    if progress.get('account_created') is None:
        # Most accounts carry no creation time of their own: one lookup for the whole release, not one per piece.
        progress['account_created'] = _epoch(user.get('created_at')) or facts.account_created(owner_id)
    markers: list[dict] = []
    markers_read = False
    for job in page:
        reason = _early_refusal(tx, job, now, progress['spans'], placement, beyond_reach)
        if reason is None:
            if not markers_read:
                markers, markers_read = facts.deletions(owner_id, MAX_DELETIONS_READ), True
            reason = piece_refusal(facts, owner_id, user, progress['account_created'], job, listed, markers)
        if reason in TEMPORARY:
            waited = job.get('enqueued_at') if reason == 'recent' else None
            due = waited + MIN_WAIT_SECONDS if waited is not None else now + LOOK_AGAIN_SECONDS
            first = progress['again'] or {'after': progress['after'], 'at': due}
            progress['again'] = {**first, 'at': min(first['at'], due)}
        progress['after'] = {'at': job['capture_at'], 'id': job['segment_id']}
        if reason is None:
            binding, start = _binding(job), job['capture_at']
            span = {
                'start': start,
                'end': start + job['duration_seconds'],
                'source': _source(binding),
                'client_device_id': binding.get('client_device_id'),
            }
            progress['released'] += 1
            progress['spans'] = [*progress['spans'], span][-SPANS_KEPT:]
            owner[FIELD] = progress
            return job, None
        PASSED_OVER.labels(reason).inc()
    owner[FIELD] = progress
    return None, 'passed_over'
