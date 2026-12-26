"""Speaker evidence for units Go Batch transcribed: the same proof ``load_reference`` gives for Python's own.

Go labels its lines ``final:batch:<key>`` like Python, but the unit lives in workerd, so Firestore has no job for
it. workerd answers for the proved owner only and refuses what was deleted, revoked or expired. The privacy,
deletion and cloud sync checks are then made here too, in Firestore, exactly as for a Python unit. Audio is read
from the staging copy workerd names, by generation.
"""

import logging
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from google.api_core.exceptions import NotFound
from prometheus_client import Counter

from config.policy import ProjectionPolicy
from database import batch_pipeline_reads
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_final_pass import ReferenceUnavailable, receipt_owners
from utils.batch_pipeline import go_session, go_unit_slots
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.go_transport import GoAdmissionRefused, GoAdmissionUnavailable
from utils.batch_pipeline.session_objects import fetch_session_audio

logger = logging.getLogger(__name__)

LOOKUPS = Counter(
    'omi_go_unit_evidence_total',
    'Go Batch units the speaker step looked up after Firestore had no job, by answer. Repeated privacy checks do '
    'not count. ``unavailable``: workerd did not answer, so the unit counts as not found. ``held``: the rollout '
    'does not include this account yet.',
    ['outcome'],
)
for _outcome in ('ready', 'absent', 'refused', 'expired', 'merged', 'unavailable', 'held'):
    LOOKUPS.labels(_outcome)

INLINE_SECONDS = 2.0  # About as long as one read and one embedding already take after a check.
PAGE = 16  # Results asked for in one call. workerd may answer fewer when they are large.
SEALED_BYTES_PER_SECOND = 32000 * 4 / 3 + 1  # Staged audio is PCM16 at 16 kHz, encrypted and base64.


@dataclass(frozen=True)
class GoUnit(WorkItem):
    engine_epoch: int = 1  # Marks a session-log item for ``session_objects``.


Reference = tuple[GoUnit, str, ProjectionBinding, ProjectionPolicy]


def _reference(uid: str, piece: dict) -> Reference:
    key, start, end = piece['key'], float(piece['capture_start']), float(piece['capture_end'])
    generation = int(piece['privacy_generation'])
    item = GoUnit(
        segment_id=key,
        owner_id=uid,
        capture_at=start,
        audio_uri=piece['audio_uri'],
        duration_seconds=end - start,
        priority=Priority.FRESH,
        privacy_generation=generation,
    )
    # Go never splits a piece into parts and always trusts its speaker labels: Python's record-origin shape.
    binding = ProjectionBinding(
        owner_id=uid,
        job_id=go_session.upload_handle([key]),
        content_id=key,
        segment_ids=(key,),
        private_cloud_sync_enabled=True,
        privacy_generation=generation,
        language=piece.get('language') or None,
        record_origin=True,
    )
    return item, f'workerd:{key}#{piece["result_sha256"]}', binding, ProjectionPolicy(authoritative_labels=True)


def _refusal(piece: dict, owners: frozenset) -> tuple[str, ReferenceUnavailable] | None:
    if piece['state'] == 'refused':
        return 'refused', ReferenceUnavailable('failed_incomplete_coverage', 'erasure')
    if piece['state'] == 'expired':
        return 'expired', ReferenceUnavailable('skipped_expired', 'artifact_cleaned')
    if piece['conversation_id'] not in owners:
        return 'merged', ReferenceUnavailable('skipped_merged')
    return None


def _read(store, uid, units, conversation_id, source_ids, read_budget) -> dict[str, tuple[str, object]]:
    """``{unit: (outcome, reference or refusal)}`` for the units workerd knows. Raises when it did not answer."""
    pieces = go_session.unit_evidence(uid, sorted(units), timeout=read_budget.timeout(10))
    if not pieces:
        return {}
    owners = receipt_owners(conversation_id, source_ids)
    refusals = {piece['key']: _refusal(piece, owners) for piece in pieces}
    ready = [piece for piece in pieces if refusals[piece['key']] is None]

    def authority(tx):
        # A deletion or a revoked setting raises here, as it does for a Python unit.
        for generation in sorted({int(piece['privacy_generation']) for piece in ready}):
            tx.check_privacy(uid, (conversation_id, *sorted(source_ids)), expected_generation=generation)
        user = (
            tx.client.collection('users')
            .document(uid)
            .get(field_paths=['private_cloud_sync_enabled'], transaction=tx.transaction, timeout=read_budget.timeout(3))
        )
        return not account_recording_policy_denies(user.to_dict() or {})

    if ready and not batch_pipeline_reads.read_snapshot(store, authority, read_budget):
        off = ReferenceUnavailable('failed_incomplete_coverage', 'erasure')
        refusals.update((piece['key'], ('refused', off)) for piece in ready)
        ready = []
    found: dict[str, tuple[str, object]] = {key: refusal for key, refusal in refusals.items() if refusal is not None}
    found.update((piece['key'], ('ready', _reference(uid, piece))) for piece in ready)
    return found


def load_references(store, uid, units: Sequence[str], conversation_id, *, source_ids=(), read_budget) -> dict:
    """``{unit: reference or ReferenceUnavailable}``. A unit neither engine knows is left out."""
    if not go_unit_slots.admitted(uid):
        LOOKUPS.labels('held').inc(len(units))
        return {}
    try:
        found = _read(store, uid, units, conversation_id, source_ids, read_budget)
    except (GoAdmissionRefused, GoAdmissionUnavailable) as error:
        # Notes must not wait for workerd: without an answer the speakers stay unresolved.
        LOOKUPS.labels('unavailable').inc(len(units))
        logger.warning('event=go_unit_evidence outcome=unavailable exception_type=%s', type(error).__name__)
        return {}
    LOOKUPS.labels('absent').inc(len(units) - len(found))
    for outcome, _ in found.values():
        LOOKUPS.labels(outcome).inc()
    return {unit: value for unit, (_, value) in found.items()}


def unchanged(store, uid, references: dict, conversation_id, *, source_ids=(), read_budget) -> bool:
    """Whether every reference still reads the same. No answer is a failure, never a yes."""
    found = _read(store, uid, list(references), conversation_id, source_ids, read_budget)
    return {unit: value for unit, (_, value) in found.items()} == references


class Results:
    """The words of the referenced Go units, read a page at a time and handed out once each."""

    def __init__(self, uid: str, references: dict, read_budget):
        self._uid, self._budget, self._pages = uid, read_budget, {}
        self._wanted = {unit: ref[1] for unit, ref in references.items() if isinstance(ref[0], GoUnit)}

    def take(self, unit: str) -> dict:
        if unit not in self._pages:
            page = [unit, *(u for u in self._wanted if u != unit and u not in self._pages)][:PAGE]
            # workerd fills an answer in key order, so results before this one can use up its room.
            for keys in (page, [unit]):
                self._budget.begin()
                pieces = go_session.unit_evidence(self._uid, keys, results=True, timeout=self._budget.timeout(10))
                for piece in pieces or ():
                    key = piece['key']
                    if 'result' in piece and self._wanted.get(key) == f'workerd:{key}#{piece["result_sha256"]}':
                        self._pages[key] = piece['result']
                if unit in self._pages:
                    break
            else:
                raise ReferenceUnavailable('failed_incomplete_coverage', 'no_result')
        self._wanted.pop(unit, None)
        payload = dict(self._pages.pop(unit))
        # Go drops speech spans that disagree with its own accounting. They only decide which lines are kept,
        # and that was settled when the lines were written.
        payload.pop('speech_spans', None)
        return payload


def fetch_audio(artifacts, item: GoUnit, read_budget) -> bytes:
    read_budget.begin()
    read_budget.reserve(int(item.duration_seconds * SEALED_BYTES_PER_SECOND))
    try:
        return fetch_session_audio(artifacts, item, timeout=read_budget.timeout(30))
    except NotFound as error:
        raise ReferenceUnavailable('skipped_expired', 'artifact_cleaned') from error


class Check:
    """Revalidates Go units, however many, in one call: a card can hold hundreds of short pieces.

    The check before each piece's audio reaches the voice model covers every unit of the card and holds for
    ``INLINE_SECONDS``. A joined check, made before anything is saved or published, always asks again.
    """

    def __init__(self, references: dict, run, inline: dict | None = None):
        self.references, self._run = references, run
        self._inline = inline  # Shared by one card's checks: every reference, and when they last held.

    def __call__(self) -> bool:
        if self._inline is None:
            return self._run(self.references)
        began = time.monotonic()
        if began - self._inline.get('at', float('-inf')) < INLINE_SECONDS:
            return True
        if not self._run(self._inline['references']):
            return False
        self._inline['at'] = began
        return True

    def join(self, others: Iterable['Check']) -> 'Check':
        merged = dict(self.references)
        for other in others:
            merged.update(other.references)
        return Check(merged, self._run)


def joined(checks: Sequence) -> list:
    """The same checks, with every Go unit's made in one call."""
    go = [check for check in checks if isinstance(check, Check)]
    return [check for check in checks if not isinstance(check, Check)] + ([go[0].join(go[1:])] if go else [])
