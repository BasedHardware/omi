"""Save the playable audio of a conversation Go Batch published, from the audio workerd keeps in staging.

workerd owns the work: it lists the pieces that have no saved audio yet, runs one save per session at a time and
asks again until ``settle_audio`` finishes it. Every step is idempotent, so tasks may repeat, overlap or arrive
out of order. A piece whose audio cannot be saved gets a state on its row, never a silent acknowledgement.
"""

import logging
import time
from collections import Counter as Tally
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from google.api_core.exceptions import NotFound
from google.cloud import firestore
from prometheus_client import Counter

from config.batch_conversation_speakers import batch_unit_scope
from database import conversations as conversations_db
from database import audio_purge, conversation_tombstones, session_audio_purge_jobs
from database._client import get_firestore_client, run_transactional
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.batch_pipeline_store import FirestoreStore
from database.go_conversation_purge import merged_cloud_sync
from utils.batch_pipeline import go_session, piece_audio
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.batch_pipeline.projection import projection_exception_transient
from utils.batch_pipeline.record_projection_rebuild import persist_sync_playback
from utils.batch_pipeline.session_objects import fetch_session_audio
from utils.conversations.final_pass_split import derived_piece_ids
from utils.other import storage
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
# What workerd records for a piece. ``conflict``: its name holds other or unidentified audio, which is left alone.
# ``no_retained_text``: the conversation holds none of its words now. Both stay owed and are looked at again
# whenever their session is saved. ``staged_missing`` is final: there is nothing left to save from.
STATE = {'stored': 'saved', 'present': 'saved'}
# The states nobody looks at again, so every save that settles one leaves less to do.
FINAL = ('stored', 'present', 'no_words', 'staged_missing')
SETTLED = ('stored', 'present', 'no_words', 'no_retained_text', 'conflict', 'staged_missing')
# The owed outcomes are asked for again; the others are final. ``merging``: a merge is running on the target.
# ``target_changed``: the target was merged away or deleted while the audio was written.
OWED = ('blocked', 'failed', 'redirect_unresolved', 'merging', 'target_changed')
# Nothing may be saved: every piece of the session takes the outcome as its state.
# ``row_sync_off``: the conversation itself says cloud sync is off, so audio stored there could not be played.
# Unlike the others it is looked at again whenever the session is saved, in case the row is corrected.
REFUSED = ('gone', 'sync_off', 'row_sync_off', 'unsupported_protection')
# Rows Go created, live recordings it joined, and conversations the session's own was merged into.
ROW_SYNC_OFF = ('created', 'joined', 'merged')
MERGE_HOPS = 16
# A long save records its progress this often, so one cut short does not start over.
BATCH = 50
# A save ends here and workerd asks for the next one, because it holds a pool thread that may be held for 60 s.
SAVE_SECONDS = 45
for _outcome in (*SETTLED, 'row_sync_off', 'failed'):
    PIECES.labels(_outcome)
for _outcome in ('saved', *REFUSED, *OWED, *(f'row_sync_off_{kind}' for kind in ROW_SYNC_OFF)):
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


def _mark_synced(client, uid, session, conversation_id) -> None:
    """Rows Go published before it wrote the flag lack it, so voice learning and label repair skip them.

    A v3 card copies the flag from the hidden recording it starts with and then keeps its own, so a
    card built from such a row is corrected with it. The flag also permits voice learning, so every
    recording the card draws on must allow it, and what a manual merge wrote on its result stays.
    """
    user = client.collection('users').document(uid)
    conversations = user.collection('conversations')
    ref = conversations.document(conversation_id)

    @firestore.transactional
    def commit(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        owner = user.get(transaction=tx).to_dict() or {}
        if (
            row.get('sync_batch_session_id') != session
            or row.get('deleted')
            or row.get('private_cloud_sync_enabled') is not None
            or account_recording_policy_denies(owner)
        ):
            return
        refs = [conversations.document(cid) for cid in sorted({c['conversation_id'] for c in row.get('claims') or []})]
        cards = [(card, card.get(transaction=tx).to_dict() or {}) for card in refs]
        corrected = []
        for card, copy in cards:
            first, *others = copy.get('v3_recording_ids') or ['']
            if not copy.get('v3_derived') or first != conversation_id or copy.get('private_cloud_sync_enabled'):
                continue
            if (copy.get('external_data') or {}).get('merge_metadata'):
                continue
            rows = [conversations.document(rid).get(transaction=tx).to_dict() or {} for rid in others]
            if all(merged_cloud_sync([other]) for other in rows):
                corrected.append(card)
        for permitted in (ref, *corrected):
            tx.update(permitted, {'private_cloud_sync_enabled': True})

    run_transactional(client, commit, transient=True)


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


def _parts(retained, segments: int) -> list[tuple[float, float]] | None:
    """None for the whole piece, or only the parts whose words are left."""
    if sum(not s['split_piece'] for s in retained) >= segments:
        return None
    return [(s['start'], s['end']) for s in retained if s['end'] > s['start']]


def _save_piece(save: '_Save', piece: dict) -> str:
    """What happened to one piece: a member of ``SETTLED``, ``failed`` or a refusal by the owner."""
    start, end, key = piece['capture_start'], piece['capture_end'], piece['key']
    if not piece['segments']:
        return 'no_words'
    retained = piece_audio.retained_segments(save.row, save.segments, start, end, f'final:batch:{key}')
    if not retained:
        return 'no_retained_text'
    if not piece['audio_uri']:
        return 'staged_missing'
    parts = _parts(retained, piece['segments'])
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
            wav = fetch_session_audio(save.artifacts, item)
        except NotFound:
            return 'staged_missing'
        cuts = piece_audio.slices(wav, start, parts)
        # Read after the fetch: the owner may have turned sync off (SCA-9622) or changed the protection level since.
        refusal, level = save.check_owner()
        if refusal:
            return refusal
        save.level = level
        save.owe()
        created = lambda blob: save.unchecked.append((key, blob))
        results = [piece_audio.store(save.uid, save.target, at, pcm, save.level, created) for at, pcm in cuts]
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
    results = set()
    for a, b in parts or [(0.0, duration)]:
        at = item.capture_at + a
        found = [
            piece_audio.compare(bucket, name, at, round((b - a) * 16000), None)
            for name in piece_audio.names(save.uid, save.target, at, save.level)
        ]
        results.add(next((f for f in found if f), 'stored'))
    if 'stored' in results:
        name, _, generation = item.audio_uri.partition('#')
        if not save.artifacts.bucket.blob(name.split('/', 3)[3], generation=int(generation)).exists():
            return 'staged_missing'
    return next(r for r in ('conflict', 'stored', 'present') if r in results)


class _Save:
    """One save of one session into the live conversation that holds its words."""

    def __init__(self, client, uid, session, origin, target, row, level, dry_run, deadline):
        self.client, self.uid, self.session, self.origin, self.target = client, uid, session, origin, target
        self.row, self.level, self.dry_run, self.deadline = row, level, dry_run, deadline
        self.segments = _segments(uid, row)
        self.artifacts = artifacts_for(FirestoreStore(f'batch_pipeline_{current_stage()}'))
        self.counts: Tally[str] = Tally()
        self.obligation: str | None = None
        self.states: dict[str, str] = {}  # What is still to be recorded.
        self.unchecked: list[tuple[str, Any]] = []  # Written since the owner's settings were last read.

    def owe(self) -> None:
        """Written before the first upload. A delete and a manual merge owe their own later erasures, but an account
        wipe removes the owner without one. It stays owed when the save dies, fails or loses its target, and only
        this save retires it."""
        if self.obligation is None:
            self.obligation = session_audio_purge_jobs.owe(self.uid, self.target)

    def check_owner(self) -> tuple[str | None, str]:
        """``_policy`` now. The owner may have turned sync off while the last piece was uploaded, so what this save
        wrote since the previous look is then erased: those generations only, never an object it found."""
        refusal, level = _policy(self.client, self.uid, self.row)
        if refusal == 'sync_off' and self.unchecked:
            with storage.audio_purge_gate(self.uid):
                for _, blob in self.unchecked:
                    try:
                        audio_purge.delete_generation(blob)
                    except NotFound:
                        pass  # Another erasure was first.
            for key in {key for key, _ in self.unchecked}:
                if self.states.pop(key, None) == 'saved':
                    self.counts['stored'] -= 1
        self.unchecked = []
        return refusal, level

    def _moved(self) -> str | None:
        """Only a target that is still the same live conversation after a write may be recorded."""
        if self.obligation is None:
            return None
        state, now, _ = _target(self.client, self.uid, self.session, self.origin)
        if (state, now) == ('live', self.target):
            return None
        return 'merging' if state == 'merging' else 'target_changed'

    def run(self, pieces) -> tuple[str, dict[str, str]]:
        """The outcome, and the piece states that are still to be recorded."""
        try:
            outcome = self._run(pieces)
        finally:
            if self.unchecked:  # It stopped before the last look at the owner's settings.
                self.check_owner()
        return outcome, {} if outcome in ('merging', 'target_changed') else self.states

    def _run(self, pieces) -> str:
        """Saves the pieces, and leaves the states still to be recorded in ``states``.

        Out of time, it ends early, but never before a piece is final. Pieces that are only looked at again come
        back in the next save, so ending on those alone could repeat the same save for ever.
        """
        advanced = False
        for piece in pieces:
            result = _save_piece(self, piece)
            if result in REFUSED:
                return self._moved() or result
            self.counts[result] += 1
            if result != 'failed':
                self.states[piece['key']] = STATE.get(result, result)
            # workerd never changes a saved piece, so one that may still be erased waits.
            waiting = {key for key, _ in self.unchecked}
            ready = {key: state for key, state in self.states.items() if key not in waiting}
            if len(ready) >= BATCH and not self.dry_run:
                if moved := self._moved():
                    return moved
                go_session.settle_audio(self.uid, self.session, ready, finished=False)
                self.states = {key: state for key, state in self.states.items() if key in waiting}
            advanced = advanced or result in FINAL
            if advanced and not self.dry_run and time.monotonic() >= self.deadline:
                break
        if self.dry_run:
            return 'saved'
        # Every piece reads the settings before its upload, so only the last one written needs another look.
        refusal = self.check_owner()[0] if self.unchecked else None
        if moved := self._moved():
            return moved
        if refusal == 'sync_off':
            return refusal
        if self.obligation is not None and not self.counts['failed']:
            session_audio_purge_jobs.retire(self.obligation)
        self._publish()
        return 'failed' if self.counts['failed'] else 'saved'

    def _publish(self) -> None:
        if self.row.get('sync_batch_session_id') == self.session and self.row.get('private_cloud_sync_enabled') is None:
            # Before the wake below rebuilds a v3 card from the row.
            _mark_synced(self.client, self.uid, self.session, self.target)
        # Also when nothing is left to write: an earlier save may have died before it listed its audio.
        persist_sync_playback(self.uid, self.target, self.row, on_listing=LISTINGS.inc)


def save(uid: str, session: str, *, dry_run: bool = False) -> dict[str, int]:
    """Save what is missing and settle it with workerd. Raises when the request must be retried.

    ``dry_run`` checks every piece the same way and writes nothing.
    """
    deadline = time.monotonic() + SAVE_SECONDS
    listed = go_session.unsaved_audio(uid, session)
    if listed is None:
        SESSIONS.labels('gone').inc()
        return {'gone': 1}
    origin, pieces = listed
    client = get_firestore_client()
    counts: Tally[str] = Tally()
    states: dict[str, str] = {}
    state, target, row = _target(client, uid, session, origin)
    if state == 'live':
        outcome, level = _policy(client, uid, row)
        if outcome is None and row is not None and row.get('private_cloud_sync_enabled') is False:
            outcome = 'row_sync_off'
        if outcome is None:
            try:
                # Explicitly live. Without a transaction this already never uses a remembered decision.
                assert_batch_write_allowed(client, None, uid, conversation_ids=(target,), live=True)
                work = _Save(client, uid, session, origin, target, row, level, dry_run, deadline)
                counts = work.counts
                outcome, states = work.run(pieces)
            except BatchPrivacyBlocked:
                outcome = 'blocked'  # A migration, a purge or a deletion grace period can still end.
    else:
        outcome = 'redirect_unresolved' if state == 'unresolved' else state
    if dry_run:
        return {**counts, outcome: 1}
    if outcome in REFUSED:
        states = {**{piece['key']: outcome for piece in pieces}, **states}
    if outcome == 'row_sync_off':  # Speech without a player: the unsaved-share alert counts it.
        PIECES.labels(outcome).inc(sum(1 for piece in pieces if piece['segments']))
    for name, count in counts.items():
        PIECES.labels(name).inc(count)
    if outcome not in OWED:
        go_session.settle_audio(uid, session, states, finished=True)
    elif states:
        go_session.settle_audio(uid, session, states, finished=False)
    kind = 'merged' if target != origin else 'created' if origin == session else 'joined'
    SESSIONS.labels(f'{outcome}_{kind}' if outcome == 'row_sync_off' else outcome).inc()
    logger.info(
        'event=go_session_audio outcome=%s %s', outcome, ' '.join(f'{k}={v}' for k, v in sorted(counts.items()))
    )
    return {**counts, outcome: 1}


def erase_saved_audio(uid: str, conversation_ids: list[str]) -> None:
    """Erase the stored chunks of these conversations in this order, for the runner of ``session_audio_purge_jobs``.

    Not the delete path's purge: that also covers original recordings, which a survivor may still need.
    """
    with storage.audio_purge_gate(uid):
        for conversation_id in conversation_ids:
            storage.delete_conversation_chunks(uid, conversation_id)
