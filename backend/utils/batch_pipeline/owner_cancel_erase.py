"""Production eraser for owner-cancelled batch uploads (see ``owner_cancel``).

Reuses the privacy purge's unit helpers. Every erasing transaction re-proves
that the unit is still the owner's and still fenced by owner cancellation, so a
row the fence did not write is never touched. Objects go before metadata, so a
partial failure leaves the rows reachable for the next call.
"""

from datetime import datetime, timedelta, timezone
from functools import cache, partial
from typing import Any, Callable

from google.cloud import firestore

from database import archive_links
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_projection_finish import PROJECTION_FINISH_STATES, projection_finish_state_fields
from database.batch_pipeline_projection_outbox import arm
from database.batch_pipeline_purge import delete_job, erase_artifact, row_references
from database.batch_pipeline_shadow_hook import mirror_refresh
from database.batch_pipeline_source_reuse import TABLE as SOURCE_REUSE_TABLE, receipt_id
from database.batch_pipeline_staging import artifact_id
from database.conversation_markers import MERGE_FIELDS
from database.conversation_tombstones import COLLECTION as DELETED_CONVERSATIONS, ERASES_VOICE_SAMPLES
from database.sync_ledger import LEDGER_RETENTION_DAYS
from utils.batch_pipeline.owner_cancel import JOB_PREFIX, MERGE_HOPS, OriginalsUnproven, is_owner_cancelled
from utils.batch_pipeline.retention import delete_batch_object
from utils.other.storage import ArchiveOwnershipUnresolved, delete_unlinked_upload_archives


class UnitNotFenced(RuntimeError):
    """The unit changed owner or fence after the cancel; nothing is erased."""


class FirestoreEraser:
    def __init__(
        self,
        namespace: str,
        *,
        client: Any = None,
        delete_uri: Callable[[str, str], object] = delete_batch_object,
        delete_archives: Callable[..., int] = delete_unlinked_upload_archives,
    ):
        self.namespace = namespace
        self._client = client
        self.delete_uri = delete_uri
        self.delete_archives = delete_archives

    @property
    def client(self) -> Any:
        return self._client if self._client is not None else get_data_plane_firestore_client()

    def _collection(self, table: str) -> Any:
        return self.client.collection(f'{self.namespace}_{table}')

    def erase_unit(self, uid: str, segment_id: str) -> None:
        reference = self._collection('jobs').document(segment_id)
        snapshot = reference.get()
        if not snapshot.exists:
            return
        job = snapshot.to_dict() or {}
        if job.get('owner_id') != uid or not is_owner_cancelled(job):
            raise UnitNotFenced('unit is not fenced for this owner')

        def fence(transaction: Any) -> None:
            current = reference.get(transaction=transaction)
            row = current.to_dict() or {}
            if current.exists and (row.get('owner_id') != uid or not is_owner_cancelled(row)):
                raise UnitNotFenced('unit fence changed before erasure')

        result = self._collection('results').document(segment_id).get().to_dict() or {}
        for uri in sorted(row_references(job) | row_references(result)):
            self.delete_uri(uid, uri)
            artifact = self._collection('artifacts').document(artifact_id(segment_id, uri)).get()
            if artifact.exists:
                data = artifact.to_dict() or {}
                if data.get('owner_id') not in (None, uid):
                    raise UnitNotFenced('artifact owner mismatch')
                erase_artifact(uid, self.namespace, artifact, data, self.delete_uri, fence=fence, client=self.client)
        self._release_source(segment_id, job.get('source_reuse_key'), fence)
        # A committed unit has a place in the owner's order; its empty marker keeps later recordings moving.
        delete_job(self.client, self.namespace, snapshot, retain_ordering=True, fence=fence)

    def _release_source(self, segment_id: str, key: str | None, fence: Callable[[Any], None]) -> None:
        """Forget that an erased unit owned its source file, or the same file sent again would wait for it."""
        if not key:
            return
        reference = self._collection(SOURCE_REUSE_TABLE).document(receipt_id(key))

        @firestore.transactional
        def release(transaction: Any) -> None:
            fence(transaction)
            row = reference.get(transaction=transaction).to_dict() or {}
            if row.get('segment_id') == segment_id:
                transaction.delete(reference)

        release(self.client.transaction())

    def _trail(self, uid: str, conversation_id: str) -> tuple[list[str], bool]:
        """The conversations the text went through by merges, and whether the owner deleted the last one."""
        owner, trail = self.client.collection('users').document(uid), [conversation_id]
        for _ in range(MERGE_HOPS):
            marker = owner.collection(DELETED_CONVERSATIONS).document(trail[-1]).get().to_dict() or {}
            row = owner.collection('conversations').document(trail[-1]).get(['sync_merged_into']).to_dict() or {}
            target = marker.get('sync_merged_into') or row.get('sync_merged_into')
            if not target and marker.get('kept_by_merge'):
                target = archive_links.manual_target(self.client, uid, trail[-1], None)
            if not target:
                # Every delete writes this field and no merge does: a merge keeps the words, so it keeps their originals.
                deleted = marker.get(ERASES_VOICE_SAMPLES) is not None
                return trail, deleted and not any(marker.get(name) for name in MERGE_FIELDS)
            trail.append(target)
        return trail, False

    def text_deleted(self, uid: str, conversation_ids: list[str]) -> bool:
        return bool(conversation_ids) and all(self._trail(uid, cid)[1] for cid in conversation_ids)

    def settle_siblings(self, uid: str, stopped: tuple[str, ...], published: tuple[str, ...]) -> None:
        now = datetime.now(timezone.utc)
        touched = []
        for segment_id in stopped:
            # Completion of the upload counts an ``erased`` unit as settled without text.
            if self._mark_stopped(uid, segment_id, now):
                touched.append(('results', segment_id))
        for segment_id in published:
            if self._due(uid, segment_id, now.timestamp()):
                touched.append(('results', segment_id))
                break  # One published unit closes the whole upload.
        mirror_refresh(self.namespace, touched)

    def _mark_stopped(self, uid: str, segment_id: str, now: datetime) -> bool:
        job_ref = self._collection('jobs').document(segment_id)
        result_ref = self._collection('results').document(segment_id)

        @firestore.transactional
        def mark(transaction: Any) -> bool:
            if job_ref.get(transaction=transaction).exists or result_ref.get(transaction=transaction).exists:
                return False
            transaction.set(
                result_ref,
                {
                    'segment_id': segment_id,
                    'owner_key': privacy_owner_key(uid),
                    'projection_state': 'erased',
                    'expires_at': now + timedelta(days=LEDGER_RETENTION_DAYS),
                },
            )
            return True

        return mark(self.client.transaction())

    def _due(self, uid: str, segment_id: str, now: float) -> bool:
        reference = self._collection('results').document(segment_id)
        job = self._collection('jobs').document(segment_id).get().to_dict() or {}
        policy = (job.get('policy_parts') or {}).get('projection') or {}

        @firestore.transactional
        def due(transaction: Any) -> bool:
            row = reference.get(transaction=transaction).to_dict() or {}
            state = row.get('projection_state')
            if row.get('owner_key') != privacy_owner_key(uid) or state not in PROJECTION_FINISH_STATES:
                return False
            fields = projection_finish_state_fields(state, now, async_projection=policy.get('async_projection') is True)
            transaction.update(reference, {**fields, **arm(row, now)})
            return True

        return due(self.client.transaction())

    def erase_hold(self, uid: str, hold_id: str) -> None:
        from utils.sync.owner_cancel_legacy import FirestoreLegacyEraser

        FirestoreLegacyEraser().erase_hold(uid, hold_id)

    def erase_archives(
        self,
        uid: str,
        job_id: str,
        paths: tuple[str, ...] = (),
        keep: tuple[str, ...] = (),
        own: tuple[str, ...] = (),
        others: tuple[str, ...] = (),
        times: tuple[tuple[float, float], ...] = (),
    ) -> None:
        # Older receipts only have the router's job id. New receipts also record
        # the exact objects returned by create-only archive writes, including reused ones.
        trail = cache(partial(self._trail, uid))

        def merged(firsts: tuple[str, ...]) -> set[str]:
            return {cid for first in firsts for cid in trail(first)[0]}

        @cache
        def apart(conversation_id: str) -> bool:
            last = self.client.collection('users').document(uid).collection('conversations').document
            row = last(trail(conversation_id)[0][-1]).get(['started_at', 'finished_at']).to_dict() or {}
            start, end = row.get('started_at'), row.get('finished_at')
            if not (start and end):
                return False  # Nothing says that the words of the originals are not there too.
            return all(end.timestamp() <= at or until <= start.timestamp() for at, until in times)

        def skip(filed: list[str]) -> bool:
            named = [cid for cid in filed if cid not in merged(tuple(filter(apart, others)))]
            return bool(named) and all(trail(cid)[1] or not merged(own).isdisjoint(trail(cid)[0]) for cid in named)

        try:
            self.delete_archives(uid, job_id.removeprefix(JOB_PREFIX), paths, keep=keep, skip=skip)
        except ArchiveOwnershipUnresolved as error:
            raise OriginalsUnproven('others of the owner may belong to the upload') from error
