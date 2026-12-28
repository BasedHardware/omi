"""Save the playable audio of a conversation Go Batch published, from the audio workerd keeps in staging.

workerd owns the work: it lists the pieces that have no saved audio yet, runs one save per session at a time and
asks again until ``settle_audio`` finishes it. Every step is idempotent, so tasks may repeat, overlap or arrive
out of order. A piece whose audio cannot be saved gets a state on its row, never a silent acknowledgement.
"""

import logging
import threading
import time
from collections import Counter as Tally
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable, Collection

from google.api_core.exceptions import NotFound
from google.cloud import firestore
from prometheus_client import Counter, Gauge

from config.batch_conversation_speakers import batch_unit_scope
from config.go_audio_saver import saver_chunks_only
from config.go_batch import go_refuses_id, production_session_cohort, workerd_url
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
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.batch_pipeline_store import FirestoreStore
from database.go_conversation_purge import GO_SESSION_BINDING
from database.record_projection_rebuild import go_only as _go_only
from database.recording_cuts import SEND_BLOCKED
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.batch_pipeline import go_session, piece_audio
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.go_transport import AudioListUnavailable, GoAdmissionUnavailable
from utils.batch_pipeline.projection_errors import projection_exception_transient
from utils.batch_pipeline.record_projection_rebuild import persist_sync_playback
from utils.batch_pipeline.session_objects import fetch_session_audio
from utils.conversations.final_pass_split import derived_piece_ids
from utils.other import storage
from utils.speakers import auto_enroll
from utils.sync.stage import current_stage

logger = logging.getLogger(__name__)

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
NEWEST_MISSING = Gauge(
    'omi_go_session_audio_missing_newest_upload_seconds',
    'Upload time of the newest staged copy this process found missing, 0 for none',
)
# What workerd records for a piece. ``conflict``: no free name within 5 ms; stored audio is left alone.
# ``no_retained_text``: the conversation holds none of its words now. Both stay owed and are looked at again
# whenever their session is saved. ``staged_missing`` is final: there is nothing left to save from.
STATE = {'stored': 'saved', 'present': 'saved'}
# The states nobody looks at again, so every save that settles one leaves less to do.
FINAL = ('stored', 'present', 'no_words', 'staged_missing')
# ``held``: a legal hold keeps what an earlier save stored of a card its owner has deleted since. Nothing is written
# beside it, and the piece stays owed: once the hold is over a save erases it and stores the rest.
SETTLED = ('stored', 'present', 'no_words', 'no_retained_text', 'conflict', 'staged_missing')
# The owed outcomes are asked for again; the others are final. ``merging``: a merge is running on the target.
# ``target_changed``: the target was merged away or deleted while the audio was written.
# ``handed_back``: the saver stored the pieces, and Cloud Run is asked to list them with the conversation's raw audio.
# ``left_out``: workerd takes no more audio of this session, and nothing this save wrote is kept.
OWED = ('blocked', 'failed', 'redirect_unresolved', 'merging', 'target_changed', 'handed_back', 'left_out')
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
GATE_WAITS = (1, 2, 4)  # Seconds between tries to erase while another deletion of the owner's is running.
# A save ends here and workerd asks for the next one, because it holds a pool thread that may be held for 60 s.
SAVE_SECONDS = 45
for _outcome in (*SETTLED, 'row_sync_off', 'failed', 'held', 'erased'):
    PIECES.labels(_outcome)
for _outcome in ('saved', 'unlisted', 'gate_busy', *REFUSED, *OWED, *(f'row_sync_off_{kind}' for kind in ROW_SYNC_OFF)):
    SESSIONS.labels(_outcome)


@dataclass(frozen=True)
class _Piece(WorkItem):
    engine_epoch: int = 1  # Marks a session-log item for ``session_objects``.


# These answer for the owner or the whole conversation, never for one piece: after one of them no other piece is written.
STOPS_SAVE = (
    BatchPrivacyBlocked,
    legal_holds.LegalHoldActive,
    legal_holds.LegalHoldAuthorityUnavailable,
    legal_holds.DestructiveGateTakeover,
)
# Nothing of the owner's may be erased now.
STOPS_ERASURE = (
    legal_holds.LegalHoldActive,
    legal_holds.LegalHoldAuthorityUnavailable,
    legal_holds.DestructiveOperationInProgress,
)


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
    segments = conversations_db.decode_transcript_segments_verified(
        uid, row.get('transcript_segments'), bool(row.get('transcript_segments_compressed'))
    )
    derived = derived_piece_ids(segments)
    units = []
    for segment in segments:
        marker = SimpleNamespace(
            provider_speaker=segment.get('provider_speaker'), speaker_id_scope=segment.get('speaker_id_scope')
        )
        units.append({**segment, 'unit': batch_unit_scope(marker), 'split_piece': str(segment.get('id')) in derived})
    return units


def _deletions(row: dict) -> tuple:
    return row.get('deleted_spans') or None, row.get(SEND_BLOCKED) or None, bool(row.get('v3_audio_purge_pending'))


def _parts(retained, segments: float) -> list[tuple[float, float]] | None:
    """None for the whole piece, or only the parts whose words are left."""
    if sum(not s['split_piece'] for s in retained) >= segments:
        return None
    return [(s['start'], s['end']) for s in retained if s['end'] > s['start']]


_newest_missing = 0.0
_missing_lock = threading.Lock()  # Saves run beside each other.


def _missing(audio_uri: str) -> str:
    """The copy is gone. When it was uploaded tells an expired or already known loss from a new one."""
    global _newest_missing
    # An object's generation is its upload time in microseconds.
    generation = audio_uri.rpartition('#')[2]
    with _missing_lock:
        _newest_missing = max(_newest_missing, int(generation) / 1e6 if generation.isdigit() else 0.0)
        NEWEST_MISSING.set(_newest_missing)
    return 'staged_missing'


def _no_copy(save: 'Save', piece: dict, lines: list, earlier: list[Any]) -> str:
    """No staged copy. What an earlier save stored stays: it can be the only copy of what the owner has left. Of a piece
    without any words left only deleted sound is stored, and what lies around it, also with such a piece's mark."""
    if not lines:
        start, key = piece['capture_start'], piece['key']
        own = [
            blob
            for blob in earlier
            if (of := blob.metadata.get('piece'))
            and (of == key or not save.has_words_of(of))
            and not save.others_in(
                key, start, [piece_audio.span_of(blob, start) or (0.0, piece['capture_end'] - start)]
            )
        ]
        if own and (stopped := save.stopped()):
            return stopped
        return 'no_retained_text' if save.take_back(key, own) else 'held'
    if piece.get('saved'):
        logger.warning('event=go_session_audio outcome=saved_piece_not_cut')
        return 'present'
    return _missing(piece['audio_uri'] or '')


def _unreadable(error: Exception) -> str:
    """One unreadable object must not hold back the session's other pieces."""
    if isinstance(error, STOPS_SAVE) or transient(error):
        raise error
    logger.error('event=go_session_audio outcome=unreadable exception_type=%s', type(error).__name__)
    return 'failed'


def _save_piece(save: 'Save', piece: dict) -> str:
    """What happened to one piece: a member of ``SETTLED``, ``failed`` or a refusal by the owner."""
    start, end, key = piece['capture_start'], piece['capture_end'], piece['key']

    def created(blob: Any) -> None:
        save.unchecked.append((key, blob))
        save.unsettled.append((key, blob))

    if not piece['segments']:
        return 'no_words'
    lines: list = piece_audio.retained_segments(save.row, save.segments, start, end, f'final:batch:{key}')
    parts = _parts(lines, piece['segments'])
    # Beside a card its owner deleted everything but that card's time is stored, pauses too.
    gone = save.deleted_in(piece)
    if gone:
        parts = piece_audio.without([(0.0, end - start)] if parts is None else parts, gone)
        lines = piece_audio.without([(line['start'], line['end']) for line in lines], gone)
    if not lines:
        parts = []  # No words of its own are left, so none of its sound is new.
    earlier: list[Any] = []
    if gone and not save.dry_run:
        if save.earlier is None:
            if stopped := save.stopped():
                return stopped
            save.list_earlier()
        # A save that broke off can have stored more of it than its owner has left now.
        earlier = [blob for blob in save.earlier or [] if piece_audio.near(blob, start, end)]
    # What lies in the deleted cards as a whole is known by its time alone, also when its staged copy is gone.
    cards = [(max(a, start), min(b, end)) for a, b in save.cards if a < end and b > start]
    whole = [blob for blob in earlier if piece_audio.lies_in(blob, cards)]
    if whole and (stopped := save.stopped()):
        return stopped
    if not save.take_back(key, whole):
        return 'held'
    earlier = [blob for blob in earlier if blob not in whole]
    if not lines and not earlier:
        return 'no_retained_text'
    if not piece['audio_uri']:
        return _no_copy(save, piece, lines, earlier)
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
        pcm = piece_audio.samples_of(save.fetch(item))
        # Only this piece's own sound counts: another device's piece can lie at the same time.
        own = [(place, blob) for blob in earlier if (place := piece_audio.place_in(blob, pcm, start))]
    except NotFound:
        return _no_copy(save, piece, lines, earlier)
    except Exception as error:
        return _unreadable(error)
    good = [place for place, _ in own if not piece_audio.reaches(place, gone)]
    replaced = [(place, blob) for place, blob in own if piece_audio.reaches(place, gone)]
    if good:
        parts = piece_audio.without(parts or [], good)
        save.leaned += [(key, blob) for place, blob in own if place in good]
    # An object with deleted time can be of a shorter piece of the same sound, which is settled and not looked at again.
    # What it holds beside that piece's words is stored again too, although they are not this piece's.
    held = piece_audio.divided([(0.0, end - start)], [place for place, _ in own])[0] if replaced else []
    beside = piece_audio.without(save.others_in(key, start, piece_audio.without(held, gone)), good)
    nothing_new = (not lines or (own and not parts)) and not beside
    # What asks or erases stays outside ``_unreadable``: an error there is never this piece's alone.
    # Read after the fetch: the owner may have turned sync off (SCA-9622) or changed the protection level since.
    if replaced or not nothing_new:
        if stopped := save.stopped(ask=bool(replaced) or save.obligation is None):
            return stopped
    if nothing_new:
        if replaced:
            save.lean({key: ''})
        if not save.replace(key, replaced, pcm, start):
            return 'held'
        return 'present' if lines else 'no_retained_text'
    again: list[tuple[float, float]] = []
    if replaced:
        again, parts = piece_audio.divided(parts or [], [place for place, _ in replaced])
        again = sorted([*beside, *piece_audio.without(again, beside)])
    if replaced and save.on_hold():
        return 'held'
    save.owe(key)
    # First the new objects, then a note about each that was there already, then the erasure: what the owner has left is
    # never without a stored copy.
    try:
        results = [save.store_again(key, at, sound) for at, sound in piece_audio.slices(pcm, start, again)]
    except Exception as error:
        return _unreadable(error)
    if 'conflict' in results:
        return 'failed'
    if replaced:
        save.lean({key: ''})
    if not save.replace(key, replaced, pcm, start):
        return 'held'
    if not lines:
        return 'no_retained_text'
    try:
        results += [save.store(at, sound, created) for at, sound in piece_audio.slices(pcm, start, parts)]
    except Exception as error:
        return _unreadable(error)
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

    def __init__(self, client, uid, session, origin, target, row, level, dry_run, deadline, last_try=False):
        self.last_try = last_try
        self.client, self.uid, self.session, self.origin, self.target = client, uid, session, origin, target
        self.row, self.level, self.dry_run, self.deadline = row, level, dry_run, deadline
        self.segments = self.lines_of(row)
        self.shown = self.left_of(row, self.segments)
        self.deleted = piece_audio.deleted_times(row, self.segments, self.shown)
        self.cards = piece_audio.deleted_times(row, [], [])
        self.artifacts = artifacts_for(FirestoreStore(f'batch_pipeline_{current_stage()}'))
        self.counts: Tally[str] = Tally()
        self.obligation: str | None = None
        self.marks: dict[str, str] = {}  # On each object of new sound: whose it is.
        self.cut_again = False  # The owner deleted a card just before its sound was recorded.
        self.states: dict[str, str] = {}  # What is still to be recorded.
        self.unchecked: list[tuple[str, Any]] = []  # Written since the owner's settings were last read.
        self.unsettled: list[tuple[str, Any]] = []  # Written, and not yet recorded by workerd.
        self.leaned: list[tuple[str, Any]] = []  # Found stored with sound of a piece that is not yet recorded.
        self.again: set[str] = set()  # Pieces with sound written in place of an earlier save's.
        self.beside: list[dict] = []  # The pieces with deleted time in them.
        self.earlier: list[Any] | None = None  # What earlier saves stored around those, once it is listed.

    def lines_of(self, row: dict) -> list[dict]:
        return _segments(self.uid, row)

    def left_of(self, row: dict, lines: list[dict]) -> list[dict]:
        """The lines of cards the owner still has. Raises while a deletion is under way."""
        return piece_audio.undeleted(self.uid, row, lines, capture=True)

    def target_now(self) -> tuple[str, str, dict | None]:
        return _target(self.client, self.uid, self.session, self.origin)

    def fetch(self, item: _Piece) -> bytes:
        return fetch_session_audio(self.artifacts, item)

    def put(self, start: float, pcm: bytes, created: Callable[[Any], None] = lambda _blob: None, **options: Any) -> str:
        return piece_audio.store(self.uid, self.target, start, pcm, self.level, created, on_found=self.found, **options)

    def store(self, start: float, pcm: bytes, created: Callable[[Any], None]) -> str:
        return self.put(start, pcm, created, marks=self.marks)

    def store_again(self, key: str, start: float, pcm: bytes) -> str:
        """Store what an earlier save's object holds beside a deleted card, before that object is erased.

        The conversation had this sound before this save, so no refusal that comes later erases it. The mark of its piece
        is for a later deletion (``_no_copy``).
        """
        self.again.add(key)
        return self.put(start, pcm, marks={'piece': key})

    def others_in(self, key: str, start: float, parts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        """Which of these parts of a piece hold words of another piece. Of a line that reaches into a deleted card its own
        side counts."""
        zero, unit = self.row['started_at'].timestamp() - start, f'final:batch:{key}'
        said = [(zero + line['start'], zero + line['end']) for line in self.segments if line['unit'] != unit]
        said = piece_audio.without(said, [(a - start, b - start) for a, b in self.deleted])
        return [(a, b) for a, b in parts if any(a < last and b > first for first, last in said)]

    def has_words_of(self, key: str) -> bool:
        """Whether the owner still has words of this piece in the conversation."""
        zero, unit = self.row['started_at'].timestamp(), f'final:batch:{key}'
        said = [(zero + line['start'], zero + line['end']) for line in self.segments if line['unit'] == unit]
        return bool(piece_audio.without(said, self.deleted))

    def replace(self, key: str, replaced: list[tuple[tuple[float, float], Any]], pcm: bytes, start: float) -> bool:
        """Erase these objects of earlier saves. What this save wrote of their sound takes their place, so no refusal that
        comes later erases it either (``store_again``). False when a legal hold may forbid it."""
        if not self.take_back(key, [blob for _, blob in replaced]):
            return False
        if places := [place for place, _ in replaced]:
            at = lambda blob: piece_audio.place_in(blob, pcm, start)
            # A cut can lie a sample beside the place it was made for.
            within = lambda own: piece_audio.covered(own[0], own[1] - own[0], places, 1.5 / piece_audio.RATE)
            kept = [one for one in self.unsettled if (own := at(one[1])) and within(own)]
            self.again |= {of for of, _ in kept}
            for job, files in _by_save(kept).items():
                session_audio_purge_jobs.note(job, kept=[file for _, file in files])
            self.unchecked = [one for one in self.unchecked if one not in kept]
            self.unsettled = [one for one in self.unsettled if one not in kept]
        return True

    def on_hold(self) -> bool:
        """Whether nothing may be erased. A hold that cannot be read counts as one."""
        try:
            hold = legal_holds.read_legal_hold(self.uid, firestore_client=self.client)
        except legal_holds.LegalHoldAuthorityUnavailable:
            return True
        return hold is not None and hold['active']

    def owe(self, key: str) -> None:
        """Written before the first upload. A delete and a manual merge owe their own later erasures, but an account
        wipe removes the owner without one, and nobody saves a session again once it is on the leave-out list
        (``erase_unrecorded``). It stays owed when the save dies, fails or loses its target, and only this save retires
        it."""
        if self.obligation is None:
            save = {'session': self.session, 'origin': self.origin}
            self.obligation = session_audio_purge_jobs.owe(self.uid, self.target, save=save)
        self.marks = {'save': self.obligation, 'piece': key}

    def lean(self, states: dict[str, str]) -> None:
        """Before pieces are recorded: tell the saves that wrote it whose sound these need. One that broke off can still
        have it erased (``erase_unrecorded``)."""
        for job, leans in self._leans(states).items():
            try:
                noted = session_audio_purge_jobs.note(job, leans=leans)
            except session_audio_purge_jobs.UploadBeingErased as error:
                raise GoAdmissionUnavailable('an earlier upload is being erased') from error  # The next save stores it.
            files = set() if noted else {lean['file'] for lean in leans}
            if not all(_there(blob) for key, blob in self.leaned if key in states and _file(blob) in files):
                raise GoAdmissionUnavailable('an earlier upload is gone')

    def _leans(self, keys: Collection[str]) -> dict[str, list[dict[str, Any]]]:
        """What these pieces need of stored sound, by the obligation of the save that wrote it. Of its own sound this save
        says so: another one can need the same for the same piece, and only a note of its own does not hold it back."""
        of = {'session': self.session, 'origin': self.origin}
        return {
            job: [{**of, 'file': file, 'piece': key, 'own': job == self.obligation} for key, file in files]
            for job, files in _by_save([one for one in self.leaned if one[0] in keys]).items()
        }

    def found(self, blob: Any) -> None:
        """This object already holds sound of the piece that is being stored, so the piece is recorded without it."""
        self.leaned.append((self.marks['piece'], blob))

    def policy(self) -> tuple[str | None, str]:
        return _policy(self.client, self.uid, self.row)

    def check_owner(self) -> tuple[str | None, str]:
        """``policy`` now. The owner may have turned sync off while the last piece was uploaded, so what this save
        wrote since the previous look is then erased."""
        refusal, level = self.policy()
        if refusal == 'sync_off' and self.unchecked:
            self.erase(self.unchecked, unless_needed=True)
        self.unchecked = []
        return refusal, level

    def stopped(self, *, ask: bool = True) -> str | None:
        """Why this save may not touch the conversation's sound any more, else None. ``ask`` workerd too: the person, or
        the conversation a merge moved the session to, can be on the leave-out list by now."""
        refusal, level = self.check_owner()
        if refusal:
            return refusal
        self.level = level
        return 'left_out' if ask and not self.settle({}) else None

    def settle(self, states: dict[str, str]) -> bool:
        """Have workerd record these states. When it takes no more, what it never recorded of this save is erased."""
        into = None if self.target == self.origin else self.target
        self.lean(states)
        try:
            taken = go_session.settle_audio(self.uid, self.session, states, finished=False, into=into)
        except AudioListUnavailable:
            # It answers this before it records anything. The next list may name this person, and then nobody asks again.
            if self.unsettled:
                try:
                    self.erase(self.unsettled, unless_needed=True)
                except STOPS_ERASURE:
                    pass  # ``erase_unrecorded`` looks at it again.
            raise
        if taken:
            # workerd names only saved pieces, so what is stored of another one needs a note of its own.
            partly = [one for one in [*self.unsettled, *self.leaned] if states.get(one[0], 'saved') != 'saved']
            for job, files in _by_save(partly).items():
                session_audio_purge_jobs.note(job, kept=[file for _, file in files])
            self.unsettled = [(key, blob) for key, blob in self.unsettled if key not in states]
            self.leaned = [(key, blob) for key, blob in self.leaned if key not in states]
            return True
        if self.unsettled:
            self.erase(self.unsettled, unless_needed=True)
        return False

    def erase(self, written: list[tuple[str, Any]], *, unless_needed: bool = False) -> None:
        """Erase what this save wrote for these pieces: those generations only, never an object it found.
        ``unless_needed``: nor one that another save found, and recorded a piece with or is about to (``lean``)."""
        for wait in (*GATE_WAITS, None):
            try:
                with storage.audio_purge_gate(self.uid):
                    if unless_needed and self.obligation is not None:
                        mine = self._leans({key for key, _ in self.leaned}).get(self.obligation, [])
                        free = session_audio_purge_jobs.claim(
                            self.obligation, [_file(blob) for _, blob in written], mine
                        )
                        written = [(key, blob) for key, blob in written if _file(blob) in free]
                    for _, blob in written:
                        try:
                            audio_purge.delete_generation(blob)
                        except NotFound:
                            pass  # Another erasure was first.
                break
            except legal_holds.DestructiveOperationInProgress:
                if wait is None:
                    raise
                time.sleep(wait)
        relist = self._relist()
        erased = {key for key, _ in written}  # A piece can have written several objects.
        PIECES.labels('erased').inc(len(erased))
        logger.info('event=go_session_audio outcome=erased pieces=%d relist=%s', len(erased), relist)
        for key in erased:
            if self.states.pop(key, None) == 'saved':
                self.counts['stored'] -= 1
        self.unsettled = [(key, blob) for key, blob in self.unsettled if key not in erased]

    def deleted_in(self, piece: dict) -> list[tuple[float, float]]:
        """The deleted time in this piece, counted from its start."""
        start, end = piece['capture_start'], piece['capture_end']
        return [(a - start, b - start) for a, b in self.deleted if a < end and b > start]

    def list_earlier(self) -> None:
        """Once for all pieces: a listing for each would use up the save's time."""
        first, last = min(p['capture_start'] for p in self.beside), max(p['capture_end'] for p in self.beside)
        LISTINGS.inc()
        self.earlier = piece_audio.saved_near(self.uid, self.target, first, last)

    def take_back(self, key: str, earlier: list[Any]) -> bool:
        """Erase these objects of earlier saves, which hold deleted time. False when a legal hold may forbid it."""
        if earlier:
            try:
                self.erase([(key, blob) for blob in earlier])
            except (legal_holds.LegalHoldActive, legal_holds.LegalHoldAuthorityUnavailable):
                return False
            self.earlier = [blob for blob in self.earlier or [] if blob not in earlier]
        return True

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
        """Only a target that is still the same live conversation may be listed and recorded. Also when this save wrote
        nothing: what an earlier one stored can hold a card that was deleted since this one began."""
        state, now, row = self.target_now()
        if (state, now) == ('live', self.target):
            if _deletions(row or {}) == _deletions(self.row):
                return None
            # The owner deleted a card meanwhile: its sound may be in what this save wrote. The next save reads anew.
            if self.unsettled:
                self.erase(self.unsettled, unless_needed=True)
            return 'target_changed'
        return 'merging' if state == 'merging' else 'target_changed'

    def run(self, pieces) -> tuple[str, dict[str, str]]:
        """The outcome, and the piece states that are still to be recorded."""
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
            raise
        if self.unchecked:
            self.check_owner()
        return outcome, {} if outcome in ('merging', 'target_changed', 'left_out') else self.states

    def _changed(self) -> str | None:
        """``_moved`` once more, after what this save wrote was recorded: workerd never changes a saved piece, and it lists
        one only for a save that asks (``settled_with_deleted``). The next save cuts out what the owner deleted just before.
        workerd owes it since it recorded the first piece, so it comes also when this one dies here."""
        moved = self._moved()
        self.cut_again = moved == 'target_changed'
        return moved

    def settled_with_deleted(self, asked: Collection[str]) -> list[dict]:
        """The settled pieces with time of a deleted card in them, beside those this save was asked for. Their sound was
        recorded together with that card's. One whose staged copy is missing can have some too, of a save that died."""
        if self.dry_run or not self.row.get('deleted_spans'):
            return []
        _, listed = go_session.unsaved_audio(self.uid, self.session, saved=True) or ('', [])
        return [{**piece, 'settled': True} for piece in listed if piece['key'] not in asked and self.deleted_in(piece)]

    def _run(self, pieces) -> str:
        """Saves the pieces, and leaves the states still to be recorded in ``states``.

        Out of time, it ends early, but never before a piece is final. Pieces that are only looked at again come
        back in the next save, so ending on those alone could repeat the same save for ever.
        """
        # workerd hands out no session of a listed person or conversation, but it doesn't know where a merge moved one. Asked
        # before the first piece: the staged copies expire, and each save would fetch them all and count them as missing.
        if self.target != self.origin and not self.dry_run and not self.settle({}):
            return self._moved() or 'left_out'
        advanced = False
        pieces = [*self.settled_with_deleted({piece['key'] for piece in pieces}), *pieces]
        self.beside = [piece for piece in pieces if piece['segments'] and self.deleted_in(piece)]
        # What is settled is cut before the time can run out. Then the shorter of two pieces with one start goes first: the
        # longer then adds only the rest, if it is the same sound.
        for piece in sorted(pieces, key=lambda p: (not p.get('settled'), p['capture_start'], p['capture_end'])):
            result = _save_piece(self, piece)
            if result in REFUSED or result == 'left_out':
                return self._moved() or self._refused(result)
            if piece.get('settled') and result == 'staged_missing':
                continue  # Known and counted before.
            self.counts[result] += 1
            if result not in ('failed', 'held'):
                self.states[piece['key']] = STATE.get(result, result)
            # workerd never changes a saved piece, so one that may still be erased waits.
            waiting = {key for key, _ in self.unchecked}
            ready = {key: state for key, state in self.states.items() if key not in waiting}
            if len(ready) >= BATCH and not self.dry_run:
                if moved := self._moved():
                    return moved
                if not self.settle(ready):
                    return 'left_out'
                self.states = {key: state for key, state in self.states.items() if key in waiting}
            advanced = advanced or result in FINAL and not piece.get('settled')
            if advanced and not self.dry_run and time.monotonic() >= self.deadline:
                break
        if self.dry_run:
            return 'saved'
        # Every piece reads the settings before its upload, so only the last one written needs another look.
        refusal = self.check_owner()[0] if self.unchecked else None
        if moved := self._moved():
            return moved
        if refusal:
            return self._refused(refusal)
        # Before anything is listed, also when this save wrote nothing.
        if not self._record():
            return 'left_out'
        if moved := self._changed():
            return moved
        owed = 'failed' if self.counts['failed'] else 'blocked' if self.counts['held'] else None
        if self.obligation is not None and owed is None:
            session_audio_purge_jobs.retire(self.obligation)
        published = self._publish()
        return published if owed is None or published == 'handed_back' else owed

    def _record(self) -> bool:
        """Have workerd record what this save wrote. False, and it is erased, when the person, or the conversation a merge
        moved the session to, is on the leave-out list by now."""
        unsettled, leaned = ({key for key, _ in some} for some in (self.unsettled, self.leaned))
        written = {
            key: state
            for key, state in self.states.items()
            if key in unsettled | self.again or key in leaned and state == 'saved'
        }
        if not self.settle(written):
            return False
        self.states = {key: state for key, state in self.states.items() if key not in written}
        return True

    def _refused(self, reason: str) -> str:
        """The owner's settings end the save. What it stored or found before is recorded, or erased for the leave-out list."""
        if not self.unsettled and not self.leaned:
            return reason
        return self._changed() or reason if self._record() else 'left_out'

    def _publish(self) -> str:
        """``saved``, or ``unlisted`` when the playback list stays unwritten: the audio is stored, and the recording
        plays once its next save lists it. ``handed_back`` when the saver may not list all of its audio."""
        if self.row.get(GO_SESSION_BINDING) == self.session and self.row.get('private_cloud_sync_enabled') is None:
            # Before the wake below rebuilds a v3 card from the row.
            _mark_synced(self.client, self.uid, self.session, self.target)
        # Also when nothing is left to write: an earlier save may have died before it listed its audio.
        chunks_only = saver_chunks_only()
        if chunks_only and not _go_only(self.target, self.row):
            return 'handed_back'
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
    if not dry_run and not go_session.settle_audio(uid, session, {}, finished=False):
        return 'left_out', {}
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
    into: str | None = None  # The conversation a merge moved the session to.
    cut_again: bool = False  # What was recorded holds a card that its owner deleted meanwhile.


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
) -> Attempt:
    """Store these pieces where the session's words are now. Settling the outcome with workerd is the caller's.

    Past ``deadline`` it ends early: pieces that are in neither ``counts`` nor ``states`` were not looked at.
    """
    client = get_firestore_client()
    counts: Tally[str] = Tally()
    states: dict[str, str] = {}
    kept, corrected, cut_again = None, {}, False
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
                if row.get('private_cloud_sync_enabled') is False:
                    kept, corrected = _correct(client, uid, session, origin, target, row, pieces, dry_run)
                    row = {**row, 'private_cloud_sync_enabled': True}
                if kept in ('target_changed', 'left_out'):
                    outcome, kept = kept, None  # Asked for again: the next save sees the new state.
                elif kept:
                    outcome = 'row_sync_off'
                else:
                    work = make(client, uid, session, origin, target, row, level, dry_run, deadline, last_try)
                    counts = work.counts
                    outcome, states = work.run(pieces)
                    cut_again = work.cut_again
            except legal_holds.DestructiveOperationInProgress:
                if not dry_run:
                    SESSIONS.labels('gate_busy').inc()
                raise  # Keep the task retry and leave the session owed.
            except BatchPrivacyBlocked:
                outcome = 'blocked'  # A migration, a purge or a deletion grace period can still end.
    else:
        outcome = 'redirect_unresolved' if state == 'unresolved' else state
    return Attempt(outcome, counts, states, kept, corrected, None if target == origin else target, cut_again)


def save(
    uid: str,
    session: str,
    *,
    dry_run: bool = False,
    last_try: bool = False,
    before_hand_back: Callable[[], None] | None = None,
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
    tried = attempt(uid, session, origin, pieces, deadline, dry_run=dry_run, last_try=last_try)
    if tried.cut_again and (listed := go_session.unsaved_audio(uid, session)) is not None:
        before, (origin, pieces) = tried.counts, listed
        tried = attempt(uid, session, origin, pieces, deadline, last_try=last_try)
        tried.counts.update(before)
    outcome, counts, states, kept, corrected = tried.outcome, tried.counts, tried.states, tried.kept, tried.corrected
    notes = {f'row_sync_off_{kept}': 1} if kept else {name: count for name, count in corrected.items() if count}
    if dry_run:
        return {**counts, **notes, outcome: 1}
    if outcome in REFUSED:
        states = {**{piece['key']: outcome for piece in pieces}, **states}
    for name, count in counts.items():
        PIECES.labels(name).inc(count)
    if outcome not in OWED or states:
        taken = go_session.settle_audio(uid, session, states, finished=outcome not in OWED, into=tried.into)
        if not taken:
            outcome, kept = 'left_out', None
    # Speech without a player: the unsaved-share alert counts it, unless it is hidden.
    if outcome == 'row_sync_off' and kept != 'before_pairing':
        PIECES.labels(outcome).inc(sum(1 for piece in pieces if piece['segments']))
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


def owe_saves(uid: str, conversation_ids: list[str]) -> None:
    """Have workerd owe one more save of what these conversations recorded, for the same runner after a card's delete.

    Only a deployment without Go has nobody to ask. In production a missing address is an error, and the row stays owed.
    """
    ids = [conversation_id for conversation_id in conversation_ids if not go_refuses_id(conversation_id)]
    if ids and (workerd_url() or production_session_cohort()):
        go_session.owe_cut_audio(uid, ids)


def _file(blob: Any) -> str:
    return blob.name.rpartition('/')[2]


def _there(blob: Any) -> bool:
    try:
        blob.reload()
    except NotFound:
        return False
    return True


def _by_save(written: list[tuple[str, Any]]) -> dict[str, list[tuple[str, str]]]:
    """``(piece, file)`` of these objects, by the obligation of the save that wrote them."""
    jobs: dict[str, list[tuple[str, str]]] = {}
    for key, blob in written:
        if job := (blob.metadata or {}).get('save'):
            jobs.setdefault(job, []).append((key, _file(blob)))
    return jobs


def _fates(uid: str, session: str, into: str | None, keys: set[str]) -> dict[str, str] | None:
    """``recorded`` or ``waiting`` for each of these pieces that is one of them. None: workerd cannot say.

    A piece waits while workerd takes the session's audio and it is the session's own: its staged copy can be gone, or a
    save is just about to record it.
    """
    try:
        accepted = go_session.settle_audio(uid, session, {}, finished=False, into=into)
    except AudioListUnavailable:
        return None
    recorded = go_session.recorded_pieces(uid, session, keys)
    if recorded is None:
        return None
    own = {key for key in keys - recorded if accepted and go_session.owns_pieces(uid, session, [key]) is not False}
    return {**dict.fromkeys(recorded, 'recorded'), **dict.fromkeys(own, 'waiting')}


def erase_unrecorded(uid: str, conversation_id: str, job: str, save: dict[str, Any]) -> bool | None:
    """Erase what an unfinished save wrote into a living conversation and workerd never recorded, for the same runner.

    An object stays while any piece whose sound it holds is recorded, by whichever save and whatever happened to the
    session since, or may still be (``_fates``). One whose erasure was begun goes also when a piece still waits: no save
    may record it with that object any more, and until it is gone none can store the sound anew. False: ask again in a
    day. None: ask again soon, because workerd cannot say, or a save has found or recorded one of them.
    """
    if save.get('erased'):
        # The run that began it can have died right after an object was gone.
        record_projection_rebuild.mark_due(uid, conversation_id)
    kept: set[str] = set(save.get('kept') or [])
    written = [blob for blob in piece_audio.written_by(uid, conversation_id, job) if _file(blob) not in kept]
    if not written:
        return True
    leans: list[dict[str, Any]] = save.get('leans') or []
    needs = {_file(blob): {(save['session'], save['origin'], blob.metadata['piece'])} for blob in written}
    for lean in leans:
        if lean['file'] in needs:
            needs[lean['file']].add((lean['session'], lean['origin'], lean['piece']))
    fates: dict[tuple[str, str, str], str] = {}
    pieces = set[tuple[str, str, str]]().union(*needs.values())
    for session, origin in sorted({(session, origin) for session, origin, _ in pieces}):
        keys = {key for of, at, key in pieces if (of, at) == (session, origin)}
        found = _fates(uid, session, None if conversation_id == origin else conversation_id, keys)
        if found is None:
            return None
        fates.update({(session, origin, key): fate for key, fate in found.items()})
    left = {file: {fates.get(piece) for piece in of} for file, of in needs.items()}
    begun = set(save.get('erased') or [])
    if safe := {file for file in begun if 'recorded' in left.get(file, ())}:
        session_audio_purge_jobs.note(job, kept=safe)  # Its erasure ends here, so a save may use it again.
    unowned = {file for file, of in left.items() if of == {None} or file in begun and 'recorded' not in of}
    if unowned:
        with storage.audio_purge_gate(uid):
            # Before it too: a list that names an erased object plays nothing.
            record_projection_rebuild.mark_due(uid, conversation_id)
            free = session_audio_purge_jobs.claim(job, unowned, leans)
            # What a save has noted goes in the next run: its record can be on the way, and is there or refused by then.
            free -= {lean['file'] for lean in leans} - begun
            # Of the rest a save can have recorded a piece since the question. None can any more.
            for session in {of for file in free for of, _, _ in needs[file]}:
                asked = {file: {key for of, _, key in needs[file] if of == session} for file in free}
                recorded = go_session.recorded_pieces(uid, session, set[str]().union(*asked.values()))
                if recorded is None:
                    return None
                free = {file for file in free if not asked[file] & recorded}
            gone = [blob for blob in written if _file(blob) in free]
            for blob in gone:
                try:
                    audio_purge.delete_generation(blob)
                except NotFound:
                    pass
        PIECES.labels('erased').inc(len({blob.metadata['piece'] for blob in gone}))
        record_projection_rebuild.mark_due(uid, conversation_id)
        if free != unowned:
            return None
    return all('recorded' in of for file, of in left.items() if file not in unowned)
