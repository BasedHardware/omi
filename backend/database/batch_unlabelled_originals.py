"""Erase the original phone uploads of a deleted recording that carry no conversation label.

A label names the conversations an original belongs to, and the purge of a conversation erases what its label
allows. An original without one is reachable only through the intake that names its path, and the batch purge erases
that intake. So the original is judged there, just before.

It goes only on proof: every upload that names it is complete, its ledger lists every recording it fed, the owner's
deletion has erased the words of each of them, and no earlier upload wrote it. Anything less keeps the original,
counts why, and notes its path on the emptied recording, because the intake that led to it is about to go.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from prometheus_client import Counter

from config.refactor_modes import default_on
from database import batch_pipeline_privacy_queries as queries
from database.batch_shared_units import SharedUnits
from database.sync_content_documents import sync_content_document
from database.sync_ledger import is_valid_completed_sync_content_result
from utils.observability.recording_text_reasons import OriginalOutcome as Outcome

ORIGINALS = Counter(
    'omi_unlabelled_originals_total',
    'What became of the original uploads that only a deleted recording\'s batch intake names',
    ['outcome'],
)
# Parts of an upload whose recording the ledger no longer names.
UNNAMED = ('deleted_output_segments', 'superseded_segments', 'failed_segments', 'held_segments', 'reason_code')
KEPT = frozenset({Outcome.KEPT_OTHER_CONVERSATION, Outcome.KEPT_UNPROVEN})
# The archive write follows the arrival of its upload. This only absorbs clock differences.
CLOCKS = timedelta(minutes=1)


class OriginalLabelUnreadable(RuntimeError):
    """The original may belong to another conversation: it stays, and the purge stays owed."""


class UnlabelledOriginals:
    def __init__(self, client: Any, uid: str, namespaces: Iterable[str], shared: SharedUnits):
        self._client, self._uid = client, uid
        self._namespaces, self._shared = tuple(namespaces), shared

    def _judge(self, intake: Mapping[str, Any]) -> Outcome:
        content_id = intake.get('content_id')
        if intake.get('owner_id') != self._uid or not isinstance(content_id, str) or not content_id:
            return Outcome.KEPT_UNPROVEN
        ledger = sync_content_document(self._client, self._uid, content_id).get().to_dict() or {}
        result = ledger.get('result')
        if ledger.get('status') != 'completed' or not is_valid_completed_sync_content_result(result):
            return Outcome.KEPT_UNPROVEN
        named = {*(result.get('new_memories') or ()), *(result.get('updated_memories') or ())}
        if not named or any(result.get(field) for field in UNNAMED):
            return Outcome.KEPT_UNPROVEN
        named |= self._shared.fed_by(intake)
        return Outcome.ERASED if all(map(self._shared.erased, named)) else Outcome.KEPT_OTHER_CONVERSATION

    def _of(self, path: str) -> tuple[Outcome, list[str]]:
        from utils.other import storage

        if not path.startswith((f'raw-mobile-batch/{self._uid}/', f'raw-sync/{self._uid}/')):
            return Outcome.KEPT_UNPROVEN, []
        arrivals = []
        for namespace in self._namespaces:
            snapshots = queries.intakes_by_original(self._client, namespace, path)
            if len(snapshots) > queries.INTAKES_PER_ORIGINAL_MAX:
                return Outcome.KEPT_UNPROVEN, []
            for snapshot in snapshots:
                intake = snapshot.to_dict() or {}
                verdict = self._judge(intake)
                if verdict is not Outcome.ERASED:
                    return verdict, []
                arrivals.append(intake.get('upload_arrived_at'))
        if not arrivals or not all(isinstance(at, (int, float)) for at in arrivals):
            return Outcome.KEPT_UNPROVEN, []
        first_arrival = datetime.fromtimestamp(min(arrivals), timezone.utc)
        uris = []
        for blob in storage.original_generations(path):
            labelled = storage.archive_linked(blob.metadata or {})
            if labelled is None:
                raise OriginalLabelUnreadable('label of an original upload')
            if labelled:
                return Outcome.LABELLED, []  # The purge of the conversations it names decides.
            if blob.time_created is None or blob.time_created < first_arrival - CLOCKS:
                return Outcome.KEPT_UNPROVEN, []  # An upload whose intake is gone wrote it.
            uris.append(f'gs://{storage.private_cloud_sync_bucket}/{path}#{blob.generation}')
        return Outcome.ERASED if uris else Outcome.ALREADY_GONE, uris

    def going_with(self, intake: Mapping[str, Any]) -> list[str]:
        """The originals to erase before this intake, which is about to go, as generation-pinned addresses."""
        paths = intake.get('raw_capture_paths') or ()
        if (
            not paths
            or not self._shared.owner_erased_member()
            or not default_on('DELETED_RECORDING_TEXT_ERASURE_ENABLED')
        ):
            return []
        going: list[str] = []
        kept = []
        for path in dict.fromkeys(paths):
            outcome, uris = self._of(path)
            ORIGINALS.labels(outcome).inc()
            going.extend(uris)
            if outcome in KEPT:
                kept.append({'path': path, 'content_id': intake.get('content_id'), 'reason': str(outcome)})
        if kept:
            self._shared.note_kept_originals(kept)
        return going
