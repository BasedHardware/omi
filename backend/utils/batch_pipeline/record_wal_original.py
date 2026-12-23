"""Store a separate phone original without appending to, or billing, a closed recording."""

import hashlib
import uuid
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from google.cloud import firestore

from config.record_wal_duplicate import (
    DEVICE_ORIGINAL_IDS_FIELD,
    MAX_ORIGINALS,
    ORIGINAL_FIELD,
    ORIGINAL_IDS_FIELD,
    PROJECTED_ORIGINAL_IDS_FIELD,
)
from config.record_wal_packet_diff import selected_original_owner
from config.record_wal_storage import new_record_wal_route
from database import record_wal_capacity as capacity, record_wal_handoff as receipts
from database._client import run_transactional
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import FirestoreTransaction
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor
from utils.other.raw_audio import WAL_FORMAT, decode_capture
from utils.other import storage
from utils.other.record_wal_readback import retained_original
from utils.batch_pipeline.record_wal_cleanup import discard
from utils.batch_pipeline.record_wal_slots import slot_checkpoint

PURPOSE = receipts.ORIGINAL_ONLY
CHECK = object()


@dataclass(frozen=True)
class Original:
    uid: str
    cid: str
    generation: int
    protection: str
    file: dict
    binding: dict
    authorized: Callable[[FirestoreTransaction, bool], bool]
    # Set only for a copy saved after the phone's device id changed (SCA-9435): written once with the
    # reservation, never compared on a retry. Such a copy is not listed for playback and answers no status poll.
    upload: dict | None = None

    @property
    def key(self):
        return receipts.identity([PURPOSE, self.uid, self.cid, self.generation, self.file])

    def transaction(self, store, receipt=None):
        """Reserve before writing. Re-read both conversations and the complete job at commit."""
        uid, cid = self.uid, self.cid
        key, device_changed = self.key, self.upload is not None
        index = DEVICE_ORIGINAL_IDS_FIELD if device_changed else ORIGINAL_IDS_FIELD
        job = receipts.JOB_PREFIX + key
        ref = FirestoreTransaction.intake_reference(store.client, store.namespace, job)
        identity = dict(
            schema=PURPOSE,
            version=receipts.VERSION,
            purpose=PURPOSE,
            owner_id=uid,
            owner_key=privacy_owner_key(uid),
            conversation_id=cid,
            privacy_generation=self.generation,
            file_id=key,
            job_id=job,
            data_protection_level=self.protection,
            files=[self.file],
            **self.binding,
        )

        @firestore.transactional
        def update(tx):
            view = FirestoreTransaction(
                store.client, store.namespace, tx, read_budget=ArtifactReadBudget(time.monotonic() + 3, 0, 0)
            )
            snap = ref.get(transaction=tx)
            if not (device_changed or selected_original_owner(uid)) or not self.authorized(view, snap.exists):
                raise receipts.HandoffConflict('original authority changed')
            target = store.client.collection('users').document(uid).collection('conversations').document(cid)
            current = target.get(transaction=tx).to_dict() or {}
            card = (
                None if device_changed else receipts.original_card(store.client, tx, uid, cid, current, self.generation)
            )
            bound = dict(identity, original_card_id=card['id'] if card else cid)
            published = receipts.published_ids(card) if card else []
            ids = receipts.original_ids(current, index)
            listed = len(receipts.original_ids(current)) + len(
                receipts.original_ids(current, DEVICE_ORIGINAL_IDS_FIELD)
            )
            count = current.get(ORIGINAL_FIELD, 0)
            if not snap.exists:
                if receipt is not None:
                    raise receipts.HandoffConflict('reservation missing')
                if count >= MAX_ORIGINALS or len(published) >= MAX_ORIGINALS or job in ids or job in published:
                    raise receipts.HandoffConflict('invalid original count')
                destination = new_record_wal_route(uid) or storage.private_cloud_sync_bucket
                checkpoint = slot_checkpoint(destination)
                first_slot = view.get_existing('control', checkpoint) is None
                capacity.reserve(store.client, tx, uid, [self.file])
                if first_slot:
                    view.put('control', checkpoint, {'next_scan': time.time() + 1800})
                    view.flush()
                row = dict(
                    **bound,
                    kind=capacity.RESERVATION_KIND,
                    state='preparing',
                    archive_bucket=destination,
                    reservation_id=uuid.uuid4().hex,
                    original_cleanup_at=time.time() + 1800,
                    quota_bytes=self.file['size'] + capacity.ENCRYPTION_OVERHEAD,
                    **({'device_changed_upload': self.upload} if device_changed else {}),
                )
                tx.update(target, {ORIGINAL_FIELD: count + 1})
                tx.set(ref, row)
                return row
            row = snap.to_dict()
            if any(row.get(k) != v for k, v in bound.items()):
                raise receipts.HandoffConflict('original identity changed')
            if receipt is CHECK:
                return row
            if row.get('state') == 'accepted' and row.get('kind') == receipts.FILE_KIND and row.get('receipt'):
                if (
                    job not in ids
                    or (card and job not in published)
                    or (receipt is not None and receipt != row['receipt'])
                ):
                    raise receipts.HandoffConflict('original replaced')
                return row
            if row.get('state') == 'retiring' and receipt is None and row.get('kind') == capacity.RESERVATION_KIND:
                return row
            if row.get('state') != 'preparing' or row.get('kind') != capacity.RESERVATION_KIND:
                raise receipts.HandoffConflict('invalid reservation')
            if receipt is None:
                return row
            if (
                not receipt.get('generation')
                or not receipt.get('crc32c')
                or receipt.get('file_id') != key
                or any(receipt.get(k) != self.file[k] for k in ('name', 'sha256', 'size'))
            ):
                raise receipts.HandoffConflict('unverified original')
            if not receipt['uri'].startswith(
                f"gs://{row['archive_bucket']}/record-wal/{uid}/{cid}/{key}/{row['reservation_id']}/"
            ):
                raise receipts.HandoffConflict('original route changed')
            # Publish a discoverable handle in the same transaction as the receipt.
            # This list never participates in the merged conversation's playback timeline.
            if listed >= count or len(published) >= MAX_ORIGINALS or job in ids or job in published:
                raise receipts.HandoffConflict('invalid original index')
            refs, counts = capacity.read_ledgers(store.client, tx, uid)
            capacity.write_release(tx, refs, counts, [row.pop('quota_bytes')])
            row.pop('original_cleanup_at')
            # No provider work, revision change, wake, transcript or projection.
            accepted = dict(
                row,
                kind=receipts.FILE_KIND,
                state='accepted',
                receipt=receipt,
                uri=receipt['uri'],
                settled_at=time.time(),
                settlement=PURPOSE,
            )
            if card:
                tx.update(target.parent.document(card['id']), {PROJECTED_ORIGINAL_IDS_FIELD: [*published, job]})
            tx.update(target, {index: [*ids, job]})
            tx.set(ref, accepted)
            return accepted

        return run_transactional(store.client, update, transient=True)

    def playable(self, path):
        entry = self.file
        if (
            self.protection not in ('standard', 'enhanced')
            or entry['size'] > 16 * 1024 * 1024
            or entry['sample_count'] > 16000 * 300
        ):
            raise ValueError('unsupported original')
        raw = Path(path).read_bytes()
        if len(raw) != entry['size'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('original changed')
        # Decode all packets. The archive reader must prove the identical plaintext
        # on readback, including any packets absent from the live conversation.
        pcm = decode_capture(raw, dict(format=WAL_FORMAT, sample_rate='16000', channels='1', codec='opus'))
        if not pcm or len(pcm) != entry['sample_count'] * 2:
            raise ValueError('incomplete original')
        return raw

    def archive(self, store, row, raw):
        if row['state'] == 'retiring':
            discard(store, row)
            raise receipts.HandoffConflict('original retired')

        # Re-read the reservation without creating one after a concurrent purge.
        def authorize():
            if self.transaction(store, CHECK) != row:
                raise receipts.HandoffConflict('original reservation changed')

        try:
            receipt = retained_original(row, raw, authorize)
            return receipts.status(self.transaction(store, receipt))
        except Exception:
            # An ambiguous storage error may coincide with revoked consent. Never
            # compensate a winner, or drop the reservation for an uncertain write.
            if row['state'] == 'preparing':
                try:
                    winner = self.transaction(store, CHECK)
                    if winner.get('state') == 'accepted':
                        # A concurrent upload won the reservation. Read its exact generation
                        # before returning the same receipt, without another storage write.
                        verified = retained_original(winner)
                        return receipts.status(self.transaction(store, verified))
                    if winner != row:
                        raise receipts.HandoffConflict('original reservation changed')
                except (receipts.HandoffConflict, receipts.BatchPrivacyBlocked):
                    discard(store, row)
            raise

    async def retain(self, store, path):
        raw = await run_blocking(sync_executor, self.playable, path)
        row = await run_blocking(db_executor, self.transaction, store)
        return await run_blocking(storage_executor, self.archive, store, row, raw)
