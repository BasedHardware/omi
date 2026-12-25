"""Erase the original phone uploads of a deleted recording that carry no conversation label.

A label names the conversations an original belongs to, and the purge of a conversation erases what its label
allows. An original without one is reachable only through the intake that names its path, and the batch purge erases
that intake. So the original is judged there, just before.

It goes only on proof: every upload that names it is complete, its ledger lists every recording it fed, the owner's
deletion has erased the words of each of them, and no earlier upload wrote it. Anything less keeps the original,
counts why, and leaves a link to it on the emptied recording (``batch_kept_files``). Every later deletion by the same
person looks at the links again (``retry_kept``).
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from prometheus_client import Counter

from config.refactor_modes import default_on
from database import batch_pipeline_privacy_queries as queries, legal_holds
from database._client import get_data_plane_firestore_client
from database.batch_kept_files import KEPT_FIELD, change_links, file_of, link
from database.batch_shared_units import SharedUnits
from database.sync_content_documents import sync_content_document
from utils.observability.recording_text_reasons import OriginalOutcome as Outcome

ORIGINALS = Counter(
    'omi_unlabelled_originals_total',
    'What became of the original uploads that only a deleted recording\'s batch intake names',
    ['outcome'],
)
# Parts of an upload whose recording the ledger no longer names.
UNNAMED = ('deleted_output_segments', 'superseded_segments', 'failed_segments', 'held_segments', 'reason_code')
KEPT = frozenset({Outcome.LABELLED, Outcome.KEPT_OTHER_CONVERSATION, Outcome.KEPT_UNPROVEN})
# The archive write follows the arrival of its upload. This only absorbs clock differences.
CLOCKS = timedelta(minutes=1)


class OriginalLabelUnreadable(RuntimeError):
    """The original may belong to another conversation: it stays, and the purge stays owed."""


class UnlabelledOriginals:
    def __init__(self, client: Any, uid: str, namespaces: Iterable[str], shared: SharedUnits):
        self._client, self._uid = client, uid
        self._namespaces, self._shared = tuple(namespaces), shared
        self._kept: dict[str, list[dict[str, Any]]] | None = None
        self._all_read = False

    def kept(self) -> dict[str, list[dict[str, Any]]]:
        """The links this person's emptied recordings still hold, by recording."""
        if self._kept is None:
            rows = queries.recordings_with_kept_files(self._client, self._uid)
            self._all_read = len(rows) <= queries.KEPT_FILES_MAX
            self._kept = {row.id: links for row in rows if (links := (row.to_dict() or {}).get(KEPT_FIELD))}
        return self._kept

    def _fed(self, upload: Mapping[str, Any]) -> set[str] | None:
        """Every recording an upload fed, or None if that is not known."""
        # The ledger module loads the Redis client, which nothing else here needs.
        from database.sync_ledger import is_valid_completed_sync_content_result

        content_id = upload.get('content_id')
        if not isinstance(content_id, str) or not content_id:
            return None
        ledger = sync_content_document(self._client, self._uid, content_id).get().to_dict() or {}
        result = ledger.get('result') or {}
        if ledger.get('status') != 'completed' or not is_valid_completed_sync_content_result(result):
            return None
        named = {*(result.get('new_memories') or ()), *(result.get('updated_memories') or ())}
        if not named or any(result.get(field) for field in UNNAMED):
            return None
        return named | self._shared.fed_by(upload) | set(upload.get('fed') or ())

    def _uploads(self, path: str) -> list[Mapping[str, Any]] | None:
        """Every upload that names an original: the intakes, and the links of intakes that are gone."""
        found: list[Mapping[str, Any]] = [e for kept in self.kept().values() for e in kept if e.get('path') == path]
        if not self._all_read:
            return None
        for namespace in self._namespaces:
            snapshots = queries.intakes_by_original(self._client, namespace, path)
            if len(snapshots) > queries.INTAKES_PER_ORIGINAL_MAX:
                return None
            intakes = [snapshot.to_dict() or {} for snapshot in snapshots]
            if any(intake.get('owner_id') != self._uid for intake in intakes):
                return None
            found.extend(intakes)
        return found

    def judge(self, path: str) -> tuple[Outcome, list[str]]:
        """What may become of one original, and the generation-pinned addresses to erase."""
        from utils.other import storage

        if not path.startswith((f'raw-mobile-batch/{self._uid}/', f'raw-sync/{self._uid}/')):
            return Outcome.KEPT_UNPROVEN, []
        bucket = storage.get_private_cloud_sync_bucket()
        blobs = bucket.list_blobs(prefix=path, versions=True, timeout=10, retry=None)
        blobs = [blob for blob in blobs if blob.name == path]
        if not blobs:
            return Outcome.ALREADY_GONE, []
        uploads = self._uploads(path)
        if not uploads:
            return Outcome.KEPT_UNPROVEN, []
        fed: set[str] = set()
        for upload in uploads:
            recordings = self._fed(upload)
            if recordings is None or not isinstance(upload.get('upload_arrived_at'), (int, float)):
                return Outcome.KEPT_UNPROVEN, []
            fed |= recordings
        if not all(map(self._shared.erased, fed)):
            return Outcome.KEPT_OTHER_CONVERSATION, []
        first_arrival = datetime.fromtimestamp(min(upload['upload_arrived_at'] for upload in uploads), timezone.utc)
        uris = []
        for blob in blobs:
            labelled = storage.archive_linked(blob.metadata or {})
            if labelled is None:
                raise OriginalLabelUnreadable('label of an original upload')
            if labelled:
                return Outcome.LABELLED, []  # The purge of the conversations it names decides.
            if blob.time_created is None or blob.time_created < first_arrival - CLOCKS:
                return Outcome.KEPT_UNPROVEN, []  # An upload whose intake is gone wrote it.
            uris.append(f'gs://{storage.private_cloud_sync_bucket}/{path}#{blob.generation}')
        return Outcome.ERASED, uris

    def _link(self, intake: Mapping[str, Any], kept: Mapping[str, Outcome]) -> None:
        upload = {key: intake.get(key) for key in ('content_id', 'upload_arrived_at')}
        upload['fed'] = sorted(self._shared.fed_by(intake))
        links = [link(reason, path=path, **upload) for path, reason in kept.items()]
        for cid in self._shared.emptied(intake) if links else ():
            change_links(self._client, self._uid, cid, add=links)
            self._kept = None  # Another intake of this purge may name the same original.

    def going_with(self, intake: Mapping[str, Any]) -> list[str]:
        """The originals to erase before this intake, which is about to go. A link to the others is stored first."""
        paths = intake.get('raw_capture_paths') or ()
        if not paths or not self._shared.emptied(intake) or not default_on('DELETED_RECORDING_TEXT_ERASURE_ENABLED'):
            return []
        going: list[str] = []
        kept = {}
        for path in dict.fromkeys(paths):
            outcome, uris = self.judge(path)
            ORIGINALS.labels(outcome).inc()
            going.extend(uris)
            if outcome in KEPT:
                kept[path] = outcome
        self._link(intake, kept)
        return going

    def staying_with(self, intake: Mapping[str, Any]) -> None:
        """The intake stays for units of other conversations, and so do its originals."""
        self._link(intake, dict.fromkeys(intake.get('raw_capture_paths') or (), Outcome.KEPT_OTHER_CONVERSATION))


def retry_kept(uid: str, *, firestore_client: Any = None) -> None:
    """Look again at every file this person's deleted recordings still link to, and erase what is proven now."""
    from database.batch_pipeline_purge import NAMESPACES
    from database.conversation_batch_purge_jobs import GATE_KIND
    from utils.batch_pipeline.retention import delete_batch_object

    client = firestore_client or get_data_plane_firestore_client()
    originals = UnlabelledOriginals(client, uid, NAMESPACES, SharedUnits(client, uid, NAMESPACES[0], ()))
    linked = {file_of(entry): entry for links in originals.kept().values() for entry in links}
    gone = []
    for name, entry in linked.items():
        if unit := entry.get('unit'):
            # Its last living recording took it along.
            if SharedUnits(client, uid, entry['namespace'], ()).unit_gone(unit):
                gone.append(name)
            continue
        try:
            outcome, uris = originals.judge(name)
        except OriginalLabelUnreadable:
            continue  # Its own recording keeps the link. It must not hold up the deletion that runs now.
        if outcome in KEPT:
            continue
        for uri in uris:
            # Taking the gate reads the hold, so a hold that begins between two files keeps the next one.
            with legal_holds.destructive_operation_gate(uid, kind=GATE_KIND):
                delete_batch_object(uid, uri)
        ORIGINALS.labels(outcome).inc()
        gone.append(name)
    for cid, links in originals.kept().items():
        if any(file_of(entry) in gone for entry in links):
            change_links(client, uid, cid, remove=gone)
