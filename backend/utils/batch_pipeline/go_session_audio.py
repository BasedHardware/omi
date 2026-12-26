"""Save the playable audio of a conversation Go Batch published, from the audio workerd keeps in staging.

workerd owns the work: it lists the pieces that have no saved audio yet, runs one save per session at a time and
asks again until ``settle_audio`` finishes it. Every step is idempotent, so tasks may repeat, overlap or arrive
out of order. A piece whose audio cannot be saved gets a state on its row, never a silent acknowledgement.
"""

import logging
import time
from collections import Counter as Tally
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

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
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.batch_pipeline_store import FirestoreStore
from database.go_conversation_purge import GO_SESSION_BINDING
from database.record_projection_rebuild import go_only as _go_only
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.batch_pipeline import go_session, piece_audio
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.batch_pipeline.projection_errors import projection_exception_transient
from utils.batch_pipeline.record_projection_rebuild import persist_sync_playback
from utils.batch_pipeline.session_objects import fetch_session_audio, renewed_copy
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
LONG_WAITS = Counter(
    'omi_go_session_audio_long_waits_total',
    'Saves put off again for a recording whose text landed over 7 days ago, so its staged audio expires within days',
    ['reason'],
)
# What workerd records for a piece. ``conflict``: no free name within 5 ms; stored audio is left alone.
# ``no_retained_text``: the conversation holds none of its words now. Both stay owed and are looked at again
# whenever their session is saved. ``staged_missing`` is final: there is nothing left to save from.
# ``before_pairing``: no shown card holds its words. The piece takes the state of a recording that is hidden whole.
STATE = {'stored': 'saved', 'present': 'saved', 'before_pairing': 'row_sync_off'}
# The states nobody looks at again, so every save that settles one leaves less to do.
FINAL = ('stored', 'present', 'no_words', 'staged_missing')
SETTLED = ('stored', 'present', 'no_words', 'no_retained_text', 'conflict', 'staged_missing')
# The owed outcomes are asked for again; the others are final. ``merging``: a merge is running on the target.
# ``target_changed``: while the audio was written, the target was merged away or deleted, or one of its cards was
# hidden or shown.
# ``handed_back``: the saver stored the pieces, and Cloud Run is asked to list them with the conversation's raw audio.
# ``unplaced``: the v3 builder has not placed the text of an undated recording yet, and may still hide it.
OWED = ('blocked', 'failed', 'redirect_unresolved', 'merging', 'target_changed', 'handed_back', 'unplaced')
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
HIDDEN_FIELDS = ['pre_pairing_quarantined', 'home_hidden_reason']
# Seconds cut on both sides of a hidden time. Its border is where words were recognised, which sound can overrun.
BORDER_SECONDS = 2.0
LONG_WAIT = timedelta(days=7)
# A long save records its progress this often, so one cut short does not start over.
BATCH = 50
# A save ends here and workerd asks for the next one, because it holds a pool thread that may be held for 60 s.
SAVE_SECONDS = 45
for _outcome in (*SETTLED, 'before_pairing', 'row_sync_off', 'failed', 'erased'):
    PIECES.labels(_outcome)
for _outcome in ('saved', 'unlisted', 'gate_busy', *REFUSED, *OWED, *(f'row_sync_off_{kind}' for kind in ROW_SYNC_OFF)):
    SESSIONS.labels(_outcome)
for _outcome in ('unplaced', 'cards_unread'):
    LONG_WAITS.labels(_outcome)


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


def _unplaced(row) -> bool:
    """Only an undated recording can be hidden as from before pairing after its text is published. The builder decides
    it in the commit that clears ``v3_pending``, which the text itself had set."""
    return row.get('capture_time_trust') == 'untrusted' and bool(row.get('v3_pending'))


def _shown(client, uid, row) -> tuple[list[tuple[float, float]], list[tuple[float, float]]] | None:
    """None unless some cards of an undated recording are hidden as from before pairing. Then the times that only its
    other cards hold, and the hidden times with ``BORDER_SECONDS`` on both sides. Only undated recordings feed a hidden
    card. A failed read raises, so the recording stays owed."""
    claims = row.get('claims') or []
    if row.get('capture_time_trust') != 'untrusted' or not claims:
        return None
    conversations = client.collection('users').document(uid).collection('conversations')
    refs = [conversations.document(cid) for cid in sorted({claim['conversation_id'] for claim in claims})]
    cards = {card.id: card.to_dict() for card in client.get_all(refs, field_paths=HIDDEN_FIELDS) if card.exists}
    if not any(is_pre_pairing_quarantined(card) for card in cards.values()):
        return None
    shown, hidden = [], []
    for claim in claims:
        card = cards.get(claim['conversation_id'])
        if card is not None:  # A card that is gone shows nothing.
            spans = hidden if is_pre_pairing_quarantined(card) else shown
            spans.append((claim['start'].timestamp(), claim['end'].timestamp()))
    hidden = _joined((start - BORDER_SECONDS, end + BORDER_SECONDS) for start, end in hidden)
    kept = _joined(shown)
    for start, end in hidden:
        kept = [part for a, b in kept for part in ((a, min(b, start)), (max(a, end), b)) if part[0] < part[1]]
    return kept, hidden


def _put_off(row, reason) -> None:
    """The staged audio of a recording that is put off keeps expiring, so a long wait has to reach a person."""
    since = row.get('v3_pending_since') or row.get('go_batch_last_accepted_at')
    if since is None or datetime.now(timezone.utc) - since > LONG_WAIT:
        LONG_WAITS.labels(reason).inc()


def _joined(spans) -> list[tuple[float, float]]:
    joined: list[tuple[float, float]] = []
    for start, end in sorted(spans):
        if joined and start <= joined[-1][1]:
            joined[-1] = joined[-1][0], max(joined[-1][1], end)
        else:
            joined.append((start, end))
    return joined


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


def _parts(retained, segments: int) -> list[tuple[float, float]] | None:
    """None for the whole piece, or only the parts whose words are left."""
    if sum(not s['split_piece'] for s in retained) >= segments:
        return None
    return [(s['start'], s['end']) for s in retained if s['end'] > s['start']]


def _shown_parts(shown, retained, parts, start, end) -> list[tuple[float, float]] | None:
    """``parts``, or only the shown times of its words when a hidden card reaches into the piece or holds some of them."""
    kept, hidden = shown
    words = [(start + s['start'], start + s['end']) for s in retained if s['end'] > s['start']]
    cut = [(max(a, x), min(b, y)) for a, b in words for x, y in kept]
    cut = [(a, b) for a, b in cut if b - a > piece_audio.TOLERANCE]
    lost = sum(b - a for a, b in words) - sum(b - a for a, b in cut)
    if lost <= piece_audio.TOLERANCE * len(words) and not any(a < end and b > start for a, b in hidden):
        return parts
    return [(a - start, b - start) for a, b in cut]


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
    if save.shown is not None:
        parts = _shown_parts(save.shown, retained, parts, start, end)
        if parts == []:
            return 'before_pairing'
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
        created = lambda blob: save.wrote(key, blob)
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
    results = {
        piece_audio.would_store(bucket, save.uid, save.target, item.capture_at + a, round((b - a) * 16000), save.level)
        for a, b in parts or [(0.0, duration)]
    }
    if 'stored' in results:
        name, _, generation = item.audio_uri.partition('#')
        name = name.split('/', 3)[3]
        bucket = save.artifacts.bucket
        if not bucket.blob(name, generation=int(generation)).exists() and not renewed_copy(bucket, name, generation):
            return 'staged_missing'
    return next(r for r in ('conflict', 'stored', 'present') if r in results)


class _Save:
    """One save of one session into the live conversation that holds its words."""

    def __init__(self, client, uid, session, origin, target, row, level, dry_run, deadline, last_try=False, shown=None):
        self.last_try, self.shown = last_try, shown
        self.client, self.uid, self.session, self.origin, self.target = client, uid, session, origin, target
        self.row, self.level, self.dry_run, self.deadline = row, level, dry_run, deadline
        self.segments = _segments(uid, row)
        self.artifacts = artifacts_for(FirestoreStore(f'batch_pipeline_{current_stage()}'))
        self.counts: Tally[str] = Tally()
        self.obligation: str | None = None
        self.states: dict[str, str] = {}  # What is still to be recorded.
        self.unchecked: list[tuple[str, Any]] = []  # Written since the owner's settings were last read.
        self.written: list[tuple[str, Any]] = []  # Written, and not yet recorded as saved.

    def owe(self) -> None:
        """Written before the first upload. A delete and a manual merge owe their own later erasures, but an account
        wipe removes the owner without one. It stays owed when the save dies, fails or loses its target, and only
        this save retires it."""
        if self.obligation is None:
            self.obligation = session_audio_purge_jobs.owe(self.uid, self.target)

    def wrote(self, key: str, blob) -> None:
        self.unchecked.append((key, blob))
        self.written.append((key, blob))

    def check_owner(self) -> tuple[str | None, str]:
        """``_policy`` now. The owner may have turned sync off while the last piece was uploaded, so what this save
        wrote since the previous look is then erased: those generations only, never an object it found."""
        refusal, level = _policy(self.client, self.uid, self.row)
        if refusal == 'sync_off' and self.unchecked:
            self._erase(self.unchecked)
        self.unchecked = []
        return refusal, level

    def _erase(self, objects) -> None:
        with storage.audio_purge_gate(self.uid):
            for _, blob in objects:
                try:
                    audio_purge.delete_generation(blob)
                except NotFound:
                    pass  # Another erasure was first.
        relist = self._relist()
        erased = {key for key, _ in objects}  # A piece can have written several objects.
        PIECES.labels('erased').inc(len(erased))
        logger.info('event=go_session_audio outcome=erased pieces=%d relist=%s', len(erased), relist)
        for key in erased:
            if self.states.pop(key, None) == 'saved':
                self.counts['stored'] -= 1
        self.written = [(key, blob) for key, blob in self.written if key not in erased]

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
        """Only a target that is still the same live conversation after a write may be recorded. One that was hidden
        meanwhile, or whose cards were hidden or shown, loses what this save wrote and did not record: those
        generations only, and only when what was just read says so. The staged copies stay, so a later save can store
        them again."""
        if self.obligation is None:
            return None
        state, now, row = _target(self.client, self.uid, self.session, self.origin)
        if (state, now) == ('live', self.target):
            hidden = is_pre_pairing_quarantined(row)
            if not hidden and _shown(self.client, self.uid, row) == self.shown:
                return None
            if self.written:
                self._erase(self.written)
            return 'before_pairing' if hidden else 'target_changed'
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
        return outcome, {} if outcome in ('merging', 'target_changed') else self.states

    def _run(self, pieces) -> str:
        """Saves the pieces, and leaves the states still to be recorded in ``states``.

        Out of time, it ends early, but never before a piece is final. Pieces that are only looked at again come
        back in the next save, so ending on those alone could repeat the same save for ever.
        """
        advanced = False
        # The shorter of two pieces with one start goes first: the longer then adds only the rest, if it is the same sound.
        for piece in sorted(pieces, key=lambda p: (p['capture_start'], p['capture_end'])):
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
                self.written = [(key, blob) for key, blob in self.written if key in waiting]
            advanced = advanced or result in FINAL
            if advanced and not self.dry_run and time.monotonic() >= self.deadline:
                break
        if self.dry_run:
            return 'saved'
        # Every piece reads the settings before its upload, so only the last one written needs another look.
        refusal = self.check_owner()[0] if self.unchecked else None
        if moved := self._moved():
            return moved
        if refusal:
            return refusal
        if self.obligation is not None and not self.counts['failed']:
            session_audio_purge_jobs.retire(self.obligation)
        published = self._publish()
        return 'failed' if self.counts['failed'] and published != 'handed_back' else published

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


def save(uid: str, session: str, *, dry_run: bool = False, last_try: bool = False) -> dict[str, int]:
    """Save what is missing and settle it with workerd. Raises when the request must be retried.

    ``dry_run`` checks every piece the same way and writes nothing. It counts a row it would correct as corrected.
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
    kept, corrected = None, {}
    state, target, row = _target(client, uid, session, origin)
    shown = None
    if state == 'live' and row is not None:
        outcome, level = _policy(client, uid, row)
        if outcome is None and is_pre_pairing_quarantined(row):
            outcome, kept = 'row_sync_off', 'before_pairing'
        elif outcome is None and _unplaced(row):
            outcome = 'unplaced'
            if not dry_run:
                _put_off(row, outcome)
        elif outcome is None and row.get('v3_derived'):
            outcome = 'unlisted_card'
        if outcome is None:
            try:
                shown = _shown(client, uid, row)
            except Exception:
                if not dry_run:
                    _put_off(row, 'cards_unread')
                    go_session.settle_audio(uid, session, {}, finished=False, waiting='cards_unread')
                raise
            if shown is not None and not shown[0]:
                outcome, kept = 'row_sync_off', 'before_pairing'  # Hidden whole, only not marked so.
        if outcome is None:
            try:
                assert_batch_write_allowed(client, None, uid, conversation_ids=(target,), live=True)
                if row.get('private_cloud_sync_enabled') is False:
                    kept, corrected = _correct(client, uid, session, origin, target, row, pieces, dry_run)
                    row = {**row, 'private_cloud_sync_enabled': True}
                if kept == 'target_changed':
                    outcome, kept = kept, None  # Asked for again: the next save sees the new state.
                elif kept:
                    outcome = 'row_sync_off'
                else:
                    work = _Save(client, uid, session, origin, target, row, level, dry_run, deadline, last_try, shown)
                    counts = work.counts
                    outcome, states = work.run(pieces)
                    if outcome == 'before_pairing':
                        outcome, kept = 'row_sync_off', outcome
            except legal_holds.DestructiveOperationInProgress:
                if not dry_run:
                    SESSIONS.labels('gate_busy').inc()
                raise  # Keep the task retry and leave the session owed.
            except BatchPrivacyBlocked:
                outcome = 'blocked'  # A migration, a purge or a deletion grace period can still end.
    else:
        outcome = 'redirect_unresolved' if state == 'unresolved' else state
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
    elif outcome == 'unplaced':
        go_session.settle_audio(uid, session, {}, finished=False, waiting=outcome)
    elif states:
        go_session.settle_audio(uid, session, states, finished=False)
    if outcome == 'handed_back':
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
