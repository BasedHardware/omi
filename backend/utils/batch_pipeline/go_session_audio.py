"""Save the playable audio of a conversation Go Batch published, from the audio workerd keeps in staging.

workerd owns the work: it lists the pieces that have no saved audio yet, runs one save per session at a time and
asks again until ``settle_audio`` finishes it. Every step is idempotent, so tasks may repeat, overlap or arrive
out of order. A piece whose audio cannot be saved gets a state on its row, never a silent acknowledgement.
"""

import io
import logging
import math
import time
import wave
from collections import Counter as Tally
from contextlib import suppress
from dataclasses import dataclass
from random import random
from threading import Condition
from types import SimpleNamespace
from typing import Any, Callable

from google.api_core.exceptions import NotFound
from google.cloud import firestore
from prometheus_client import Counter

from config.batch_conversation_speakers import batch_unit_scope
from config.go_audio_saver import saver_chunks_only
from config.refactor_modes import default_on
from database import conversations as conversations_db
from database import (
    audio_purge,
    conversation_tombstones,
    legal_holds,
    record_projection_rebuild,
    session_audio_purge_jobs,
    transcript_pointer,
)
from database._client import get_firestore_client
from database.audio_timeline import parse_span_blob_metadata
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.batch_pipeline_store import FirestoreStore
from database.conversation_disclosure import cut_windows
from database.go_conversation_purge import GO_SESSION_BINDING
from database.record_projection_rebuild import go_only as _go_only
from database.recording_cuts import SEND_BLOCKED
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils import encryption
from utils.batch_pipeline import go_session, go_session_audio_listing, piece_audio
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.batch_pipeline.projection_errors import projection_exception_transient
from utils.batch_pipeline.record_projection_rebuild import persist_sync_playback
from utils.batch_pipeline.session_objects import fetch_session_audio
from utils.conversations.final_pass_split import derived_piece_ids
from utils.other import storage
from utils.speakers import auto_enroll
from utils.sync.stage import current_stage

logger = logging.getLogger(__name__)

REUSED = Counter('omi_go_session_audio_reused_prefix', 'Piece attempts that reused one or more shorter playback files.')
CHECKED = Counter('omi_go_session_audio_checked', 'Playback file checks by the saver.', ['outcome'])
PIECES = Counter(
    'omi_go_session_audio_chunks_total',
    'Transcribed Go Batch pieces by what a save did with their playable audio; stored is one object written',
    ['outcome'],
)
SESSIONS = Counter(
    'omi_go_session_audio_sessions_total',
    'Go Batch playable audio saves by result; the sum is the number of saves',
    ['outcome'],
)
LISTINGS = Counter(
    'omi_go_session_audio_listings_total', 'Bucket listings made by Go Batch playable audio saves (class A operations)'
)
# What workerd records for a piece. ``conflict`` (no free name within 5 ms) and ``no_retained_text`` stay owed;
# ``deleted_span`` settles as ``no_retained_text`` so permanently cut pieces never write or spin; ``send_blocked``
# stays unsettled and owed until lifted; ``staged_missing`` is final.
STATE = {'stored': 'saved', 'present': 'saved', 'deleted_span': 'no_retained_text'}
# The states nobody looks at again, so every save that settles one leaves less to do.
FINAL = ('stored', 'present', 'no_words', 'staged_missing')
SETTLED = ('stored', 'present', 'no_words', 'no_retained_text', 'deleted_span', 'conflict', 'staged_missing')
# Owed outcomes are asked for again (``merging``, ``target_changed`` on merge/delete, ``handed_back`` to Cloud Run).
OWED = ('blocked', 'failed', 'redirect_unresolved', 'merging', 'target_changed', 'handed_back')
# Nothing may be saved: every piece of the session takes the outcome as its state.
# ``row_sync_off``: the conversation itself says cloud sync is off, so audio stored there could not be played. Also one
# that is hidden as from before pairing (``before_pairing``): a hidden recording is not saved.
# ``unlisted_card``: a manual merge made the target a v3 card without a recording, and nothing lists audio saved there
# after the merge: ``persist_sync_playback`` skips cards, and the pieces a merge copied name files fixed at the merge.
# Unlike the others these two are looked at again whenever the session is saved.
REFUSED = ('gone', 'sync_off', 'row_sync_off', 'unlisted_card', 'unsupported_protection')
# Why a row's own off was kept: ``_kept_off`` and ``_correct``. ``before_pairing`` is hidden, whatever its flag says.
ROW_SYNC_OFF = (
    'joined',
    'merged',
    'merged_sources',
    'other_writer',
    'no_words',
    'other_speech',
    'unattributed',
    'unproven',
    'disabled',
    'before_pairing',
)
CORRECT_ENV = 'GO_SESSION_AUDIO_CORRECT_SYNC_OFF_ENABLED'
UNIT = 'final:batch:'  # Before a piece's key on its lines. Python batch uses it for its own units too.
MERGE_HOPS = 16
# A long save records its progress this often, so one cut short does not start over.
BATCH = 50
# A save ends here and workerd asks for the next one, because it holds a pool thread that may be held for 60 s.
SAVE_SECONDS = 45
for _outcome in ('equal', 'different', 'missing', 'gone', 'unreadable'):
    CHECKED.labels(_outcome)
for _outcome in (*SETTLED, 'send_blocked', 'row_sync_off', 'failed', 'erased'):
    PIECES.labels(_outcome)
for _outcome in ('saved', 'unlisted', 'gate_busy', *REFUSED, *OWED, *(f'row_sync_off_{kind}' for kind in ROW_SYNC_OFF)):
    SESSIONS.labels(_outcome)


@dataclass(frozen=True)
class _Piece(WorkItem):
    engine_epoch: int = 1  # Marks a session-log item for ``session_objects``.


def transient(error: BaseException) -> bool:
    return isinstance(error, GoAdmissionUnavailable) or projection_exception_transient(error)


def _read_row(client, uid, conversation_id) -> dict | None:
    return (
        client.collection('users').document(uid).collection('conversations').document(conversation_id).get().to_dict()
    )


def _tombstoned(client, uid, conversation_id) -> bool:
    """A live read: a save acknowledges and retires its obligation on this answer."""
    tombstones = client.collection('users').document(uid).collection(conversation_tombstones.COLLECTION)
    return tombstones.document(conversation_id).get().exists


def _target(client, uid, session, conversation_id) -> tuple[str, str, dict | None]:
    """Where the session's audio belongs: ``(state, conversation id, row)``.

    ``live`` is the session's own conversation, or the live conversation it was merged into.
    ``gone`` is a deletion by the owner, and only the session's own conversation proves one: a merge
    tombstones the sources of its sources too. ``unresolved`` is a chain that cannot be followed to a live
    conversation; the audio stays owed, and deleting a survivor also deletes the sources it lists. So does
    ``merging``: a merge running on the target copies and then removes the audio it holds.
    """
    if _tombstoned(client, uid, conversation_id):
        return 'gone', conversation_id, None
    row = _read_row(client, uid, conversation_id)
    if not row or row.get('sync_batch_session_id') != session:
        return 'gone', conversation_id, None
    if not row.get('deleted'):
        return _live(conversation_id, row)
    # A merge leaves the source as a deleted row that points at its survivor; the words live on there.
    seen = {conversation_id}
    current = row
    for _ in range(MERGE_HOPS):
        survivor = current.get('sync_merged_into')
        if not survivor and current is row:
            return 'gone', conversation_id, None  # The owner deleted it.
        if not isinstance(survivor, str) or survivor in seen or '/' in survivor or len(survivor.encode()) > 256:
            return 'unresolved', conversation_id, None
        seen.add(survivor)
        if _tombstoned(client, uid, survivor):
            return 'unresolved', conversation_id, None
        current = _read_row(client, uid, survivor)
        if not current or current.get('owner_uid', uid) != uid or current.get('id', survivor) != survivor:
            return 'unresolved', conversation_id, None
        if not current.get('deleted'):
            return _live(survivor, current)
    return 'unresolved', conversation_id, None


def in_place(uid: str, session: str, conversation_id: str) -> bool:
    """Whether the session's own conversation is there: not deleted, and not merged into another."""
    state, target, _ = _target(get_firestore_client(), uid, session, conversation_id)
    return state in ('live', 'merging') and target == conversation_id


def _live(conversation_id, row) -> tuple[str, str, dict]:
    merging = row.get('status') == 'merging' or row.get('merge_job_id')
    return ('merging' if merging else 'live'), conversation_id, row


def _policy(client, uid, row) -> tuple[str | None, str]:
    """A final refusal by the owner's settings, else the stricter of the row's and the owner's protection."""
    fields = ['data_protection_level', 'private_cloud_sync_enabled']
    user = client.collection('users').document(uid).get(field_paths=fields)
    owner = user.to_dict() or {}
    levels = {row.get('data_protection_level') or 'enhanced', owner.get('data_protection_level') or 'enhanced'}
    if not user.exists or account_recording_policy_denies(owner):
        return 'sync_off', ''
    if not levels <= {'standard', 'enhanced'}:
        return 'unsupported_protection', ''
    return None, 'standard' if levels == {'standard'} else 'enhanced'


def _merged(row) -> bool:
    return bool(
        row.get('sync_merged_from') or row.get('smart_merge') or (row.get('external_data') or {}).get('merge_metadata')
    )


def _kept_off(uid, session, conversation_id, row, keys) -> str | None:
    """Why the row's own off stays, or None when only an earlier summary's default can have written it.

    Go takes audio only while its owner's sync is on, and a session's piece keys name nobody else's speech.
    """
    if conversation_id != session:
        return 'joined'
    if _merged(row):
        return 'merged_sources'
    if not _go_only(conversation_id, row):
        return 'other_writer'
    try:
        units = {segment['unit'] for segment in _segments(uid, row)}
    except (ValueError, transcript_pointer.TranscriptBlobAbsent, transcript_pointer.TranscriptShredded):
        return 'unattributed'
    if not units:
        return 'no_words'
    if None in units:
        return 'unattributed'
    return None if units <= {UNIT + key for key in keys} else 'other_speech'


def _mark_synced(client, uid, session, conversation_id, keys=(), *, dry_run=False) -> tuple[str | None, dict[str, int]]:
    """Rows Go published before it wrote the flag lack it, so voice learning and label repair skip them.

    An off that only a summary's default can have written is corrected too, if every line belongs to ``keys``, the
    session's own transcribed pieces. Returns why the row was left, and what was corrected.

    A v3 card copies the flag from the hidden recording it starts with and then keeps its own, so a
    card built from such a row is corrected with it. The flag also permits voice learning, so every
    recording the card draws on must allow it, and what a merge wrote on its result stays.
    """
    user = client.collection('users').document(uid)
    conversations = user.collection('conversations')
    ref = conversations.document(conversation_id)

    def allows(rid, tx) -> bool:
        row = conversations.document(rid).get(transaction=tx).to_dict() or {}
        flag = row.get('private_cloud_sync_enabled')
        return flag is True or (flag is None and _go_only(rid, row))

    def decide(tx) -> tuple[str | None, dict[str, int]]:
        row = ref.get(transaction=tx).to_dict() or {}
        owner = user.get(transaction=tx)
        flag = row.get('private_cloud_sync_enabled')
        if (
            row.get(GO_SESSION_BINDING) != session
            or row.get('deleted')
            or _live(conversation_id, row)[0] != 'live'
            or not owner.exists
            or account_recording_policy_denies(owner.to_dict() or {})
        ):
            return 'target_changed', {}
        if flag:
            return None, {}
        if flag is False and (reason := _kept_off(uid, session, conversation_id, row, keys)):
            return reason, {}
        refs = [conversations.document(cid) for cid in sorted({c['conversation_id'] for c in row.get('claims') or []})]
        cards = [(card, card.get(transaction=tx).to_dict() or {}) for card in refs]
        cards = [
            (c, copy) for c, copy in cards if copy.get('v3_derived') and not copy.get('private_cloud_sync_enabled')
        ]
        corrected = [
            card
            for card, copy in cards
            if not _merged(copy)
            and conversation_id in (ids := copy.get('v3_recording_ids') or [])
            and all(allows(rid, tx) for rid in ids if rid != conversation_id)
        ]
        if not dry_run:
            for permitted in (ref, *corrected):
                tx.update(permitted, {'private_cloud_sync_enabled': True})
        done = {'corrected_rows': int(flag is False), 'corrected_cards': len(corrected)}
        if flag is False and auto_enroll.retained(owner.to_dict() or {}):
            done['corrected_rows_voices_on'] = 1  # The owner also lets the app keep other people's voices.
        return None, {**done, 'left_cards': len(cards) - len(corrected)}

    if dry_run:
        return decide(None)  # Plain reads: a transaction would lock what it reads.
    return transcript_pointer.run_preloaded_transactional(client, firestore.transactional(decide), transient=True)


def _segments(uid, row) -> list[dict]:
    # Revealing speaker sidecars mutates inline segments. Keep the stored
    # snapshot intact for the quiet listing's transaction comparison.
    raw = row.get('transcript_segments')
    if isinstance(raw, list):
        raw = [dict(segment) for segment in raw]
    segments = conversations_db.decode_transcript_segments_verified(
        uid, raw, bool(row.get('transcript_segments_compressed'))
    )
    derived = derived_piece_ids(segments)
    units = []
    for segment in segments:
        marker = SimpleNamespace(
            provider_speaker=segment.get('provider_speaker'), speaker_id_scope=segment.get('speaker_id_scope')
        )
        units.append({**segment, 'unit': batch_unit_scope(marker), 'split_piece': str(segment.get('id')) in derived})
    return units


def _parts(retained, segments: int) -> list[tuple[float, float]] | None:
    """None for the whole piece, or only the parts whose words are left."""
    if sum(not s['split_piece'] for s in retained) >= segments:
        return None
    return [(s['start'], s['end']) for s in retained if s['end'] > s['start']]


def _expected_span(wav, start, parts, index, skipped, beside):
    # Independently count frames in the staged WAV and clip each retained interval on the 16 kHz clock.
    # Like ratecv, resampling ends at the last input sample, without extrapolating a partial frame.
    with wave.open(io.BytesIO(wav)) as source:
        frames = (source.getnframes() - 1) * 16000 // source.getframerate() + 1
    at, samples = start, frames
    if parts is not None:
        spans = [(a, min(frames, int(b * 16000)) - int(a * 16000)) for a, b in parts]
        offset, samples = [span for span in spans if span[1] > 0][index]
        at += offset
    return at + skipped / 16000 + beside / 1000, samples - skipped


def _read_back(save, blob, opus, wav, start, parts, index, skipped, beside, prefix=None, created=True):
    try:
        if not blob.generation:
            return 'unreadable'
        # A fresh handle keeps the upload receipt intact for the existing owner-off cleanup.
        stored = blob.bucket.blob(blob.name, generation=blob.generation)
        stored.reload(timeout=10, retry=None)
        payload = stored.download_as_bytes(if_generation_match=blob.generation, timeout=10, retry=None)
    except NotFound:
        return 'missing'
    # The same decryptor and PCM decoder as download_and_decode_chunk_blob. No archive or regional fallback.
    plain = encryption.decrypt_audio_file(payload, save.uid) if blob.name.endswith('.enc') else payload
    pcm = storage.decode_opus_to_pcm(plain, sample_rate=16000)
    span = parse_span_blob_metadata(stored.metadata)
    at, samples = _expected_span(wav, start, parts, index, skipped, beside)
    if prefix is not None:
        if prefix >= samples:
            return 'different'
        samples = prefix
    if (
        plain != opus
        or not span
        or span['sample_rate'] != 16000
        or abs(span['start'] - at) > (0 if created else piece_audio.TOLERANCE)
        or span['start'] != float(stored.metadata.get('saver_check_start', span['start']))
        or span['samples'] != samples
        or len(pcm) != 2 * samples
    ):
        return 'different'
    return 'equal'


# One look costs six document reads. The files of one recording that follow within this time share it.
ALLOWED_SECONDS = 5

CutBounds = tuple[tuple[tuple[float, float], ...], tuple[tuple[float, float], ...]]
EMPTY_CUTS: CutBounds = ((), ())


def _erasure_pending(row: dict | None) -> bool:
    return bool(
        row
        and (row.get('v3_audio_erased') or row.get('v3_audio_purge_pending') or row.get('record_audio_removal_pending'))
    )


def _cut_bounds(rows: tuple[dict | None, ...]) -> CutBounds:
    """Absolute epoch-second bounds of deleted and waiting-block spans across origin and target.

    Validates every row through ``conversation_disclosure.cut_windows(..., playback=True)`` so
    missing rows or malformed intervals in either list fail closed.
    """
    deleted: list[tuple[float, float]] = []
    blocked: list[tuple[float, float]] = []
    seen: set[int] = set()
    for row in rows:
        if not row:
            raise ValueError('Missing conversation row')
        if id(row) in seen:
            continue
        seen.add(id(row))
        cut_windows(row, playback=True)
        if row.get('deleted_spans'):
            deleted.extend(
                (a.timestamp(), b.timestamp())
                for a, b in cut_windows({'deleted_spans': row['deleted_spans']}, playback=True)
            )
        if row.get(SEND_BLOCKED):
            blocked.extend(
                (a.timestamp(), b.timestamp()) for a, b in cut_windows({SEND_BLOCKED: row[SEND_BLOCKED]}, playback=True)
            )
    return tuple(deleted), tuple(blocked)


def _cut_overlap(bounds: CutBounds, start: float, end: float) -> str | None:
    """Whether half-open ``[start, end)`` overlaps a permanent deletion or waiting send-block span."""
    deleted, blocked = bounds
    if (deleted or blocked) and not (math.isfinite(start) and math.isfinite(end) and start < end):
        raise BatchPrivacyBlocked('invalid_cut_spans')
    if any(a < end and b > start for a, b in deleted):
        return 'deleted_span'
    if any(a < end and b > start for a, b in blocked):
        return 'send_blocked'
    return None


def _assert_span_allowed(save) -> None:
    span = getattr(save, 'current_span', None)
    bounds = getattr(save, 'cut_bounds', None)
    if span is not None and bounds is not None and (cut := _cut_overlap(bounds, span[0], span[1])):
        raise BatchPrivacyBlocked(cut)


def _allow_upload(save):
    """Check the live authorities again after staging, encoding and any wait for a slot."""
    snapshots = {}
    assert_batch_write_allowed(
        save.client, None, save.uid, conversation_ids=(save.origin, save.target), snapshots=snapshots, live=True
    )
    rows = snapshots['conversations']
    origin_row, row = rows[save.origin], rows[save.target]
    if (
        origin_row.get(GO_SESSION_BINDING) != save.session
        or not row
        or row.get('deleted')
        or _erasure_pending(origin_row)
        or _erasure_pending(row)
        or row.get('private_cloud_sync_enabled') is False
        or account_recording_policy_denies(snapshots['user'])
        or (
            save.level == 'standard'
            and any(source.get('data_protection_level') != 'standard' for source in (snapshots['user'], row))
        )
        or (legal_holds.read_legal_hold(save.uid, firestore_client=save.client) or {}).get('active')
    ):
        raise BatchPrivacyBlocked('recording_privacy_changed')
    try:
        bounds = _cut_bounds((origin_row, row))
    except (ValueError, OverflowError) as error:
        raise BatchPrivacyBlocked('invalid_cut_spans') from error
    save.cut_bounds = bounds
    _assert_span_allowed(save)


class SaverGuard:
    """One pod. Reserve at the file boundary: a single session can write many pieces and cuts."""

    def __init__(
        self,
        stop_saves: int,
        check_share: float,
        retry_credit: Callable[[], bool] | None = None,
        before_check: Callable[[], None] = lambda: None,
    ):
        if stop_saves < 0 or not 0 <= check_share <= 1:
            raise ValueError('invalid playback saver stop or check share')
        self.limit, self.share = stop_saves, check_share
        self.retry_credit, self.before_check = retry_credit, before_check
        self.stored = self.active = 0
        self.reason = ''
        self.slots = Condition()

    def allow(self, save):
        """The live authorities, at most ALLOWED_SECONDS old. ``check_owner`` looks again after the last write."""
        if time.monotonic() >= save.allowed_until:
            asked = time.monotonic()
            self.before_check()
            _allow_upload(save)
            save.allowed_until = asked + ALLOWED_SECONDS
        else:
            _assert_span_allowed(save)

    def store(self, save, at, pcm, created, wav, start, parts, index):
        with self.slots:
            while self.limit and self.stored + self.active >= self.limit and not self.reason:
                self.slots.wait()
            if self.reason:
                return None
            self.active += 1

        written = None
        gone = False

        def remember(blob):
            nonlocal written
            written = blob
            created(blob)

        def fail_check():
            save.check_failed = True
            with self.slots:
                self.reason = 'check'

        def discard():
            if written is None or not written.generation or not written.metageneration:
                return
            try:
                with storage.audio_purge_gate(save.uid):
                    audio_purge.delete_generation(written)
            except NotFound:
                pass
            except Exception as error:
                # The upload marker still requires a read on every saver pod.
                logger.error('event=go_session_audio outcome=cleanup_failed exception_type=%s', type(error).__name__)

        sampled = random() < self.share

        def check(blob, opus, skipped, beside, prefix):
            nonlocal gone
            if prefix is not None and not save.reused_prefix:
                save.reused_prefix = True
                REUSED.inc()
            if written is None:
                if 'saver_check_start' not in blob.metadata and not (
                    self.limit and (sampled if prefix is None else random() < self.share)
                ):
                    return True
            elif not sampled:
                return True
            try:
                if prefix is not None:
                    opus = storage.encode_pcm_to_opus(
                        pcm[2 * skipped : 2 * (skipped + prefix)], complexity=piece_audio.OPUS_COMPLEXITY
                    )
                # Older matches without a PCM hash were proven with the default encoder effort.
                if written is None and not blob.metadata.get('pcm_sha256'):
                    opus = storage.encode_pcm_to_opus(pcm[2 * skipped :])
                args = (save, blob, opus, wav, start, parts, index, skipped, beside, prefix, written is not None)
                try:
                    outcome = _read_back(*args)
                except GoAdmissionUnavailable:
                    # A credit request to workerd failed before the GET. Retry the read, never the upload.
                    if not self.retry_credit or not self.retry_credit():
                        raise
                    outcome = _read_back(*args)
            except GoAdmissionUnavailable:
                discard()
                if not self.limit:
                    raise
                # No check ran. Stop now, even if the owner's settings changed during the credit wait.
                CHECKED.labels('unreadable').inc()
                fail_check()
                return False
            except Exception:
                outcome = 'unreadable'
            try:
                state, target, row = save.target_now()
                cut_now = False
                if target == save.target and row:
                    origin_row = row if save.origin == save.target else _read_row(save.client, save.uid, save.origin)
                    if _erasure_pending(origin_row) or _erasure_pending(row):
                        cut_now = True
                    else:
                        try:
                            bounds = _cut_bounds((origin_row, row))
                            span = getattr(save, 'current_span', None)
                            cut_now = span is not None and _cut_overlap(bounds, span[0], span[1]) is not None
                        except (ValueError, OverflowError):
                            cut_now = True
                if (
                    state == 'gone'
                    or cut_now
                    or save.policy()[0] == 'sync_off'
                    or (target == save.target and row and row.get('private_cloud_sync_enabled') is False)
                ):
                    outcome = 'gone'
                    gone = True
            except Exception:
                outcome = 'unreadable'
            CHECKED.labels(outcome).inc()
            if outcome not in ('equal', 'gone'):
                fail_check()
                discard()
            return outcome == 'equal'

        try:
            result = piece_audio.store(
                save.uid,
                save.target,
                at,
                pcm,
                save.level,
                remember,
                on_match=check,
                check_upload=sampled,
                before_write=lambda: self.allow(save),
            )
            return None if gone or save.check_failed else result
        finally:
            with self.slots:
                self.active -= 1
                self.stored += int(written is not None)
                if self.limit and self.stored == self.limit and not self.reason:
                    self.reason = 'saves'
                self.slots.notify_all()


def _save_piece(save: 'Save', piece: dict) -> str | None:
    """Return the piece state, or None if interrupted before all cuts could be saved."""
    start, end, key = piece['capture_start'], piece['capture_end'], piece['key']
    if not piece['segments']:
        return 'no_words'
    retained = piece_audio.retained_segments(save.row, save.segments, start, end, f'final:batch:{key}')
    if not retained:
        return 'no_retained_text'
    parts = _parts(retained, piece['segments'])
    if parts is None:
        if cut := _cut_overlap(save.cut_bounds, start, end):
            return cut
    else:
        kept_parts = []
        saw_deleted = False
        for a, b in parts:
            part_cut = _cut_overlap(save.cut_bounds, start + a, start + b)
            if part_cut == 'send_blocked':
                return 'send_blocked'
            if part_cut == 'deleted_span':
                saw_deleted = True
                continue
            kept_parts.append((a, b))
        if not kept_parts:
            return 'deleted_span' if saw_deleted else 'no_retained_text'
        parts = kept_parts
    if not piece['audio_uri']:
        return 'staged_missing'
    item = _Piece(
        segment_id=key,
        owner_id=save.uid,
        capture_at=start,
        audio_uri=piece['audio_uri'],
        duration_seconds=end - start,
        priority=Priority.FRESH,
    )
    if save.dry_run:
        return _would_store(save, item, parts, end - start)
    try:
        try:
            wav = save.fetch(item)
        except NotFound:
            return 'staged_missing'
        cuts = piece_audio.slices(wav, start, parts)
        # Read after the fetch: the owner may have turned sync off (SCA-9622) or changed the protection level since.
        refusal, level = save.check_owner()
        if refusal:
            return refusal
        save.level = level
        save.owe()
        results = []
        save.reused_prefix = False
        for index, (at, pcm) in enumerate(cuts):
            slice_span = (at, at + len(pcm) / 32000) if pcm else (start, end)
            if cut := _cut_overlap(save.cut_bounds, slice_span[0], slice_span[1]):
                if cut == 'send_blocked':
                    return 'send_blocked'
                continue

            def created(blob, *, _span=slice_span):
                save.unchecked.append((key, blob))
                save.written_spans.append((key, blob, _span[0], _span[1]))

            save.current_span = slice_span
            try:
                if save.guard:
                    result = save.guard.store(save, at, pcm, created, wav, start, parts, index)
                    if result is None:
                        return None  # A partial piece stays owed. A retry will recognize the cuts already stored.
                else:
                    result = save.store(at, pcm, created)
                    if result in REFUSED:
                        return result
            finally:
                save.current_span = None
            results.append(result)
    except BatchPrivacyBlocked:
        raise
    except Exception as error:
        if transient(error):
            raise
        # One unreadable object must not hold back the session's other pieces.
        logger.error('event=go_session_audio outcome=unreadable exception_type=%s', type(error).__name__)
        return 'failed'
    return next((r for r in ('conflict', 'stored', 'present') if r in results), 'failed')


def _would_store(save, item, parts, duration) -> str:
    """The dry run of one piece: the staged object must exist, and a stored one match in start and length."""
    bucket = storage.get_private_cloud_sync_bucket()
    results = {
        piece_audio.would_store(bucket, save.uid, save.target, item.capture_at + a, round((b - a) * 16000), save.level)
        for a, b in parts or [(0.0, duration)]
    }
    if 'stored' in results:
        name, _, generation = item.audio_uri.partition('#')
        if not save.artifacts.bucket.blob(name.split('/', 3)[3], generation=int(generation)).exists():
            return 'staged_missing'
    return next(r for r in ('conflict', 'stored', 'present') if r in results)


class Save:
    """One save of one session into the live conversation that holds its words."""

    guard: SaverGuard | None = None
    allowed_until = 0.0
    check_failed = False
    reused_prefix = False
    cut_bounds: CutBounds = EMPTY_CUTS
    current_span: tuple[float, float] | None = None

    def __init__(self, client, uid, session, origin, target, row, level, dry_run, deadline, last_try=False):
        self.last_try = last_try
        self.client, self.uid, self.session, self.origin, self.target = client, uid, session, origin, target
        self.row, self.level, self.dry_run, self.deadline = row, level, dry_run, deadline
        self.segments = self.lines_of(row)
        self.artifacts = artifacts_for(FirestoreStore(f'batch_pipeline_{current_stage()}'))
        self.counts: Tally[str] = Tally()
        self.obligation: str | None = None
        self.states: dict[str, str] = {}  # What is still to be recorded.
        self.unchecked: list[tuple[str, Any]] = []  # Written since the owner's settings were last read.
        self.written_spans: list[tuple[str, Any, float, float]] = []  # Written since the last live cut check.
        self.owed_cuts: dict[tuple[str, int], str] = {}

    def allow_cut(self) -> None:
        """Live cut-span and audio-erasure re-check for non-guard saves; fail closed on missing rows."""
        if time.monotonic() >= self.allowed_until:
            asked = time.monotonic()
            origin_row = _read_row(self.client, self.uid, self.origin)
            target_row = origin_row if self.target == self.origin else _read_row(self.client, self.uid, self.target)
            if not origin_row or not target_row:
                raise BatchPrivacyBlocked('recording_privacy_changed')
            if _erasure_pending(origin_row) or _erasure_pending(target_row):
                raise BatchPrivacyBlocked('recording_privacy_changed')
            try:
                self.cut_bounds = _cut_bounds((origin_row, target_row))
            except (ValueError, OverflowError) as error:
                raise BatchPrivacyBlocked('invalid_cut_spans') from error
            self.allowed_until = asked + ALLOWED_SECONDS
        _assert_span_allowed(self)

    def lines_of(self, row: dict) -> list[dict]:
        return _segments(self.uid, row)

    def target_now(self) -> tuple[str, str, dict | None]:
        return _target(self.client, self.uid, self.session, self.origin)

    def fetch(self, item: _Piece) -> bytes:
        return fetch_session_audio(self.artifacts, item)

    def store(self, start: float, pcm: bytes, created: Callable[[Any], None]) -> str:
        return piece_audio.store(self.uid, self.target, start, pcm, self.level, created, before_write=self.allow_cut)

    def owe(self) -> None:
        """Written before the first upload. A delete and a manual merge owe their own later erasures, but an account
        wipe removes the owner without one. It stays owed when the save dies, fails or loses its target, and only
        this save retires it."""
        if self.obligation is None:
            self.obligation = session_audio_purge_jobs.owe(self.uid, self.target)

    def policy(self) -> tuple[str | None, str]:
        return _policy(self.client, self.uid, self.row)

    def check_owner(self) -> tuple[str | None, str]:
        """``policy`` now. The owner may have turned sync off while the last piece was uploaded, so what this save
        wrote since the previous look is then erased: those generations only, never an object it found."""
        refusal, level = self.policy()
        if refusal == 'sync_off' and self.unchecked:
            with storage.audio_purge_gate(self.uid):
                for _, blob in self.unchecked:
                    try:
                        audio_purge.delete_generation(blob)
                    except NotFound:
                        pass  # Another erasure was first.
            relist = self._relist()
            erased = {key for key, _ in self.unchecked}  # A piece can have written several objects.
            PIECES.labels('erased').inc(len(erased))
            logger.info('event=go_session_audio outcome=erased pieces=%d relist=%s', len(erased), relist)
            for key in erased:
                if self.states.pop(key, None) == 'saved':
                    self.counts['stored'] -= 1
        self.unchecked = []
        return refusal, level

    def _relist(self) -> str:
        """A save running beside this one may have listed what was just erased, and one listed object that is gone
        keeps the whole recording from playing. The repair waits until the owner's sync is on again."""
        try:
            record_projection_rebuild.mark_due(self.uid, self.target)
            return 'queued'
        except Exception as error:  # The erasure stands: a repeated save would find nothing left to erase.
            logger.warning('event=go_session_audio outcome=relist_failed exception_type=%s', type(error).__name__)
            return 'failed'

    def _moved(self) -> str | None:
        """Only a target that is still the same live conversation after a write may be recorded."""
        if self.obligation is None:
            return None
        state, now, _ = self.target_now()
        if (state, now) == ('live', self.target):
            return None
        return 'merging' if state == 'merging' else 'target_changed'

    def _check_written_cuts(self, *, clear: bool = True) -> bool:
        """Erase any generation uploaded during the cached-check window if a cut or erasure landed on origin/target.

        Keeps each doomed generation in ``written_spans`` until its delete succeeds (or NotFound), and when
        ``clear=False`` retains surviving spans until post-publish verification completes.
        """
        if not self.written_spans:
            return False
        origin_row = _read_row(self.client, self.uid, self.origin)
        target_row = origin_row if self.target == self.origin else _read_row(self.client, self.uid, self.target)
        if not origin_row or not target_row:
            # A removed conversation row is erased by the session's purge obligation (respecting merges and holds).
            return False
        erase_all = _erasure_pending(origin_row) or _erasure_pending(target_row)
        bounds: CutBounds = EMPTY_CUTS
        if not erase_all:
            try:
                bounds = _cut_bounds((origin_row, target_row))
            except (ValueError, OverflowError):
                erase_all = True
            else:
                self.cut_bounds = bounds
        doomed = []
        surviving = []
        for entry in self.written_spans:
            _, _, start, end = entry
            if erase_all or _cut_overlap(bounds, start, end) is not None:
                doomed.append(entry)
            else:
                surviving.append(entry)
        if not doomed:
            if clear:
                self.written_spans = []
            return False
        remaining = list(surviving)
        for _, blob, _, _ in doomed:
            key = (blob.name, blob.generation)
            if key not in self.owed_cuts:
                self.owed_cuts[key] = session_audio_purge_jobs.owe_cut(self.uid, self.target, blob)
        erased_entries = []
        try:
            with storage.audio_purge_gate(self.uid):
                for entry in doomed:
                    _, blob, _, _ = entry
                    try:
                        audio_purge.delete_generation(blob)
                    except NotFound:
                        pass
                    job_id = self.owed_cuts.pop((blob.name, blob.generation), None)
                    if job_id is not None:
                        try:
                            session_audio_purge_jobs.retire(job_id)
                        except Exception as error:
                            logger.warning(
                                'event=go_session_audio outcome=retire_cut_failed exception_type=%s',
                                type(error).__name__,
                            )
                    erased_entries.append(entry)
        finally:
            remaining.extend(doomed[len(erased_entries) :])
            self.written_spans = remaining if not clear or self.owed_cuts else []
            if erased_entries:
                relist = 'skipped' if go_session_audio_listing.old_recording(self.row) else self._relist()
                erased = {key for key, _, _, _ in erased_entries}
                PIECES.labels('erased').inc(len(erased))
                logger.info('event=go_session_audio outcome=erased_cut pieces=%d relist=%s', len(erased), relist)
                for key in erased:
                    if self.states.pop(key, None) == 'saved':
                        self.counts['stored'] -= 1
        return True

    def run(self, pieces) -> tuple[str, dict[str, str]]:
        """The outcome, and the piece states that are still to be recorded."""
        return self._run_checked(pieces)

    def _run_checked(self, pieces):
        try:
            outcome = self._run(pieces)
        except BaseException:
            if self.unchecked:
                try:
                    self.check_owner()
                except Exception as error:
                    logger.error(
                        'event=go_session_audio outcome=cleanup_failed exception_type=%s', type(error).__name__
                    )
            if self.written_spans:
                try:
                    self._check_written_cuts(clear=True)
                except Exception as error:
                    logger.error(
                        'event=go_session_audio outcome=cleanup_failed exception_type=%s', type(error).__name__
                    )
            raise
        if self.unchecked:
            self.check_owner()
        if (
            outcome not in ('merging', 'target_changed', *REFUSED)
            and self.written_spans
            and self._check_written_cuts(clear=True)
        ):
            outcome = 'blocked'
        return outcome, {} if outcome in ('merging', 'target_changed') else self.states

    def _run(self, pieces) -> str:
        """Saves the pieces, and leaves the states still to be recorded in ``states``.

        Out of time, it ends early, but never before a piece is final. Pieces that are only looked at again come
        back in the next save, so ending on those alone could repeat the same save for ever.
        """
        advanced = False
        # The shorter of two pieces with one start goes first: the longer then adds only the rest, if it is the same sound.
        for piece in sorted(pieces, key=lambda p: (p['capture_start'], p['capture_end'])):
            if self.guard and self.guard.reason:
                break
            result = _save_piece(self, piece)
            if result is None:
                break
            if result in REFUSED:
                return self._moved() or result
            self.counts[result] += 1
            if result == 'send_blocked':
                continue
            if result != 'failed':
                self.states[piece['key']] = STATE.get(result, result)
            # workerd never changes a saved piece, so one that may still be erased waits.
            waiting = {key for key, _ in self.unchecked}
            ready = {key: state for key, state in self.states.items() if key not in waiting}
            if len(ready) >= BATCH and not self.dry_run:
                if moved := self._moved():
                    return moved
                if self._check_written_cuts(clear=False):
                    return 'blocked'
                ready = {key: state for key, state in self.states.items() if key not in waiting}
                if ready:
                    go_session.settle_audio(self.uid, self.session, ready, finished=False)
                    self.states = {key: state for key, state in self.states.items() if key in waiting}
                    self.written_spans = [e for e in self.written_spans if e[0] in waiting]
            advanced = advanced or result in FINAL
            if advanced and not self.dry_run and time.monotonic() >= self.deadline:
                break
        if self.dry_run:
            return 'blocked' if self.counts['send_blocked'] else 'saved'
        # Every piece reads the settings before its upload, so only the last one written needs another look.
        refusal = self.check_owner()[0] if self.unchecked else None
        if moved := self._moved():
            return moved
        if refusal:
            return refusal
        if self._check_written_cuts(clear=False):
            return 'blocked'
        if self.check_failed:
            return 'failed'  # Keep the piece owed and leave the unchecked generation off the playback list.
        if self.counts['send_blocked']:
            return 'blocked'  # Keep waiting send_blocked_spans pieces unsettled and the session owed.
        published = self._publish()
        if self._check_written_cuts(clear=True):
            return 'blocked'  # A cut raced _publish: erase overlapping generations and keep the session owed.
        if self.obligation is not None and not self.counts['failed']:
            session_audio_purge_jobs.retire(self.obligation)
        return 'failed' if self.counts['failed'] and published != 'handed_back' else published

    def _publish(self) -> str:
        """``saved``, or ``unlisted`` when the playback list stays unwritten: the audio is stored, and the recording
        plays once its next save lists it. ``handed_back`` when the saver may not list all of its audio."""
        quiet = go_session_audio_listing.old_recording(self.row)
        if self.row.get(GO_SESSION_BINDING) == self.session and self.row.get('private_cloud_sync_enabled') is None:
            # Before the wake below rebuilds a v3 card from the row. The quiet listing compares the row it is given.
            left, _ = _mark_synced(self.client, self.uid, self.session, self.target)
            if left is None:
                self.row = {**self.row, 'private_cloud_sync_enabled': True}
        # Also when nothing is left to write: an earlier save may have died before it listed its audio.
        chunks_only = saver_chunks_only()
        if chunks_only and not _go_only(self.target, self.row):
            return 'handed_back'
        if quiet:
            result = go_session_audio_listing.publish(
                self.client, self.uid, self.target, self.row, LISTINGS.inc, chunks_only
            )
            if result in ('applied', 'unchanged', 'no_chunks'):
                return 'saved'
            if result not in go_session_audio_listing.RETRY:
                return 'unlisted'
            outcome = 'error'
        else:
            outcome = persist_sync_playback(
                self.uid, self.target, self.row, on_listing=LISTINGS.inc, chunks_only=chunks_only
            )
        if outcome not in ('error', 'deferred', 'held', 'too_large'):
            return 'saved'
        if chunks_only and outcome != 'too_large':
            return 'handed_back'  # A merge while this save ran brings audio it cannot list.
        if self.last_try or outcome == 'too_large':  # Asking again would find the same pieces and the same limit.
            return 'unlisted'
        raise GoAdmissionUnavailable('playback list not written')  # The session stays owed, and the next save lists.


def _correct(client, uid, session, origin, target, row, pieces, dry_run) -> tuple[str | None, dict[str, int]]:
    """Correct the target's own off before anything is stored there, or say why it stays."""
    if target != origin:
        return 'merged', {}
    if not default_on(CORRECT_ENV):
        return 'disabled', {}
    keys = {piece['key'] for piece in pieces}
    if _kept_off(uid, session, target, row, keys) == 'other_speech':
        # The list holds unsaved pieces only, so ask workerd whether the other lines are from the session's settled ones.
        others = {segment['unit'].removeprefix(UNIT) for segment in _segments(uid, row)} - keys
        owned = go_session.owns_pieces(uid, session, others)
        if owned is None:
            return 'unproven', {}  # Looked at again, like every other off that stays.
        if owned:
            keys |= others
    return _mark_synced(client, uid, session, target, keys, dry_run=dry_run)


@dataclass
class Attempt:
    outcome: str
    counts: Tally[str]
    states: dict[str, str]  # The piece states that are still to be recorded.
    kept: str | None  # Why the row's own off stayed.
    corrected: dict[str, int]


def attempt(
    uid: str,
    session: str,
    origin: str,
    pieces: list[dict],
    deadline: float,
    *,
    dry_run: bool = False,
    last_try: bool = False,
    make: Callable[..., Save] = Save,
    guard: SaverGuard | None = None,
) -> Attempt:
    """Store these pieces where the session's words are now. Settling the outcome with workerd is the caller's.

    Past ``deadline`` it ends early: pieces that are in neither ``counts`` nor ``states`` were not looked at.
    """
    client = get_firestore_client()
    counts: Tally[str] = Tally()
    states: dict[str, str] = {}
    kept, corrected = None, {}
    state, target, row = _target(client, uid, session, origin)
    if state == 'live' and row is not None:
        outcome, level = _policy(client, uid, row)
        if outcome is None and is_pre_pairing_quarantined(row):
            outcome, kept = 'row_sync_off', 'before_pairing'
        elif outcome is None and row.get('v3_derived'):
            outcome = 'unlisted_card'
        if outcome is None:
            try:
                assert_batch_write_allowed(client, None, uid, conversation_ids=(target,), live=True)
                origin_row = row if target == origin else _read_row(client, uid, origin)
                if _erasure_pending(origin_row) or _erasure_pending(row):
                    raise BatchPrivacyBlocked('recording_privacy_changed')
                try:
                    cut_bounds = _cut_bounds((origin_row, row))
                except (ValueError, OverflowError) as error:
                    raise BatchPrivacyBlocked('invalid_cut_spans') from error
                if row.get('private_cloud_sync_enabled') is False:
                    kept, corrected = _correct(client, uid, session, origin, target, row, pieces, dry_run)
                    row = {**row, 'private_cloud_sync_enabled': True}
                if kept == 'target_changed':
                    outcome, kept = kept, None  # Asked for again: the next save sees the new state.
                elif kept:
                    outcome = 'row_sync_off'
                else:
                    work = make(client, uid, session, origin, target, row, level, dry_run, deadline, last_try)
                    work.guard = guard
                    work.cut_bounds = cut_bounds
                    counts = work.counts
                    outcome, states = work.run(pieces)
            except legal_holds.DestructiveOperationInProgress:
                if not dry_run:
                    SESSIONS.labels('gate_busy').inc()
                raise  # Keep the task retry and leave the session owed.
            except BatchPrivacyBlocked:
                outcome = 'blocked'  # A migration, a purge or a deletion grace period can still end.
    else:
        outcome = 'redirect_unresolved' if state == 'unresolved' else state
    return Attempt(outcome, counts, states, kept, corrected)


def save(
    uid: str,
    session: str,
    *,
    dry_run: bool = False,
    last_try: bool = False,
    before_hand_back: Callable[[], None] | None = None,
    guard: SaverGuard | None = None,
) -> dict[str, int]:
    """Save what is missing and settle it with workerd. Raises when the request must be retried.

    ``dry_run`` checks every piece the same way and writes nothing. It counts a row it would correct as corrected.
    """
    deadline = time.monotonic() + SAVE_SECONDS
    listed = go_session.unsaved_audio(uid, session)
    if listed is None:
        SESSIONS.labels('gone').inc()
        return {'gone': 1}
    origin, pieces = listed
    tried = attempt(uid, session, origin, pieces, deadline, dry_run=dry_run, last_try=last_try, guard=guard)
    outcome, counts, states, kept, corrected = tried.outcome, tried.counts, tried.states, tried.kept, tried.corrected
    notes = {f'row_sync_off_{kept}': 1} if kept else {name: count for name, count in corrected.items() if count}
    if dry_run:
        return {**counts, **notes, outcome: 1}
    if outcome in REFUSED:
        states = {**{piece['key']: outcome for piece in pieces}, **states}
    # Speech without a player: the unsaved-share alert counts it, unless it is hidden.
    if outcome == 'row_sync_off' and kept != 'before_pairing':
        PIECES.labels(outcome).inc(sum(1 for piece in pieces if piece['segments']))
    for name, count in counts.items():
        PIECES.labels(name).inc(count)
    if outcome not in OWED:
        go_session.settle_audio(uid, session, states, finished=True)
    elif states:
        go_session.settle_audio(uid, session, states, finished=False)
    if outcome == 'handed_back':
        if before_hand_back is not None:
            before_hand_back()
        go_session.hand_back_audio(uid, session)
    SESSIONS.labels(f'row_sync_off_{kept}' if kept else outcome).inc()
    details = {**counts, **notes}
    logger.info(
        'event=go_session_audio outcome=%s %s', outcome, ' '.join(f'{k}={v}' for k, v in sorted(details.items()))
    )
    return {**details, outcome: 1}


def erase_saved_audio(uid: str, conversation_ids: list[str]) -> None:
    """Erase the stored chunks of these conversations in this order, for the runner of ``session_audio_purge_jobs``.

    Not the delete path's purge: that also covers original recordings, which a survivor may still need.
    """
    with storage.audio_purge_gate(uid):
        for conversation_id in conversation_ids:
            storage.delete_conversation_chunks(uid, conversation_id)


def erase_cut_generation(uid: str, cut: dict[str, Any], *, firestore_client: Any = None) -> None:
    """Erase one uploaded chunk generation blocked by a concurrent cut, for ``session_audio_purge_jobs``."""
    bucket = storage.get_private_cloud_sync_bucket()
    cid, name, version = cut['cid'], cut['name'], cut['generation']
    if bucket.name != cut['bucket'] or not name.startswith(f'chunks/{uid}/{cid}/') or not version:
        raise ValueError('invalid cut purge target')
    with storage.audio_purge_gate(uid):
        blob = bucket.blob(name, generation=version)
        with suppress(NotFound):
            blob.reload(if_generation_match=version)  # Pin the metageneration for the guarded delete.
            audio_purge.delete_generation(blob)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    row = client.collection('users').document(uid).collection('conversations').document(cid).get().to_dict()
    if row and not row.get('deleted') and not go_session_audio_listing.old_recording(row):
        record_projection_rebuild.mark_due(uid, cid)
