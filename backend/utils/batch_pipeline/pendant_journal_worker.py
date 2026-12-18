"""Bridge exact, verified journal extents to the regular batch transcription ledger."""

import asyncio
from database.pendant_journal_intake import dispatch_queue, erasure_queue
from database.batch_pipeline_store import FirestoreStore
from pathlib import Path
from secrets import token_hex
import tempfile
import time

from utils.batch_pipeline.pendant_journal_wire import Source, verify
from database.pendant_journal_page import Key
from utils.executors import db_executor, run_blocking, storage_executor


class AdmissionStore(FirestoreStore):
    """Enroll the journal authority and worker lease in every batch write transaction."""

    def __init__(self, repo, verify_claim, generation):
        namespace = 'batch_pipeline_' + repo.stage
        from utils.sync.stage import current_stage

        if current_stage() in ('local', 'offline'):
            namespace = 'batch_pipeline_test_pendant_journal'
        super().__init__(namespace, firestore_client=repo.client)
        self.verify_claim = verify_claim
        self.generation = generation
        self.go_handle = None
        self.claim_token: str | None = None
        self.work_ref = None

    def prepare_go(self, uid, keys):
        """Cover a lost reply and abandoned staging with the original erasure fence."""
        from config.batch_pipeline_pendant_journal import batch_bucket_name
        from database.batch_pipeline_privacy import privacy_owner_key
        from database.pendant_journal_erasure import persisted_bucket
        from database.pendant_journal_reads import live_readers, MAX_READERS, MAX_READ_SECONDS
        from utils.batch_pipeline.go_session import ADMISSION_DEADLINE_SECONDS
        import hashlib

        bucket = batch_bucket_name()
        persisted_bucket(bucket)
        owner = privacy_owner_key(uid)
        token = token_hex(16)

        def register(view):
            snap, until = self.verify_claim(view.transaction)
            now, readers = live_readers(snap)
            deadline = time.time() + ADMISSION_DEADLINE_SECONDS + 5
            if deadline >= min(until, now + MAX_READ_SECONDS) or len(readers) >= MAX_READERS:
                raise RuntimeError('journal admission lease unavailable')
            readers[token] = now + MAX_READ_SECONDS
            view.transaction.update(snap.reference, {'readers': readers})
            view.transaction.update(self.work_ref, {'go_attempted': True})
            for key in keys:
                uri = f'gs://{bucket}/batch-pipeline/{self.namespace}/session-staging/owners/{owner}/{key}/audio'
                ref = snap.reference.collection('batch_inputs').document(hashlib.sha256(uri.encode()).hexdigest())
                view.transaction.set(ref, {'generation': self.generation, 'uri': uri})
            return deadline - 5

        return bucket, super().run(register)

    def run(self, body, *, before_attempt=None):
        def fenced(view):
            self.verify_claim(view.transaction)
            return body(view)

        return super().run(fenced, before_attempt=before_attempt)


def units(source, extents, registered_at, max_seconds):
    from utils.batch_pipeline.audio import audio_unit
    from utils.sync.files import get_opus_decoder_class

    limit = min(3000, int(max_seconds * 50))
    if limit < 1:
        raise ValueError('invalid compute unit')
    pcm = bytearray()
    first = stop = 0
    decoder = None
    for extent, original in extents:
        if extent.start != stop or decoder is None:
            if pcm:
                yield audio_unit(registered_at + first / 50, bytes(pcm))
                pcm.clear()
            decoder = get_opus_decoder_class()(16000, 1)
            first = stop = extent.start
        for packet in verify(source, extent, original):
            frame = decoder.decode(packet, 320)
            if len(frame) != 640:
                raise ValueError('unexpected pendant frame duration')
            pcm.extend(frame)
            stop += 1
            if stop - first == limit:
                yield audio_unit(registered_at + first / 50, bytes(pcm))
                pcm.clear()
                first = stop
    if pcm:
        yield audio_unit(registered_at + first / 50, bytes(pcm))


async def admit(uid, key, work_id, extents, registered_at, store):
    from utils.batch_pipeline.intake import accept_upload, JOB_PREFIX
    from starlette.responses import JSONResponse
    from utils.batch_pipeline import go_session
    from utils.batch_pipeline.go_backfill import Backfill
    import json

    # accept_upload owns language, VAD, admission, usage and publication.
    # Its content id is the durable obligation, including source coordinates.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory, 'journal.bin')
        path.touch(mode=0o600)
        response = await accept_upload(
            uid=uid,
            job_id=work_id[:32],
            content_id=work_id,
            paths=[str(path)],
            admission_store=store,
            backfill=Backfill(work_id, generation=key.generation),
            lane='backfill',
            recording_age_seconds=max(0, time.time() - registered_at),
            source='omi',
            should_lock=False,
            conversation_id=None,
            client_device_id=key.source.device,
            client_platform=None,
            intake_context={'origin': 'pendant_journal', 'recording_session_id': key.source.epoch},
            decode=lambda max_seconds: units(key.source, extents, registered_at, max_seconds),
        )
    if not isinstance(response, JSONResponse):
        return False
    body = json.loads(bytes(response.body))
    handle = body.get('job_id')
    if response.status_code == 202 and isinstance(handle, str) and go_session.is_handle(handle):
        store.go_handle = handle
        return True
    return response.status_code in (200, 202) and handle == JOB_PREFIX + work_id[:32]


async def process(client, stage, snapshot, *, bucket=None, submit=admit):
    from utils.batch_pipeline.pendant_journal_service import repository
    from utils.other.storage import get_private_cloud_sync_bucket

    row = snapshot.to_dict()
    uid = row['uid']
    repo = repository(uid, client)
    if repo.stage != stage:
        return
    owner, device, epoch, generation, page = row['key']
    key = await run_blocking(db_executor, Key, owner, Source(device, epoch), generation, page)
    token = token_hex(16)

    def reserve(tx):
        snap = snapshot.reference.get(transaction=tx)
        record = snap.to_dict()
        now = snap.read_time.timestamp()
        if not record or record.get('key') != key.payload or record.get('available', 0) > now:
            return False
        tx.update(snapshot.reference, {'available': now + 120})
        return record

    reserved = await run_blocking(db_executor, repo.transaction, reserve)
    if not reserved:
        return
    if reserved.get('go_handle'):
        from utils.batch_pipeline.go_backfill import settle_journal

        await run_blocking(storage_executor, settle_journal, repo, uid, key, snapshot.reference, reserved['go_handle'])
        return
    claimed = await run_blocking(db_executor, repo.claim_work, key, snapshot.id, token, 120)
    if not claimed:
        return
    work = repo.owner_ref(key).collection('pendant_journal_work').document(snapshot.id)

    def verify_claim(tx):
        snap = repo.check_owner(tx, key)
        now = snap.read_time.timestamp()
        actual = work.get(transaction=tx).to_dict() or {}
        if actual.get('state') != 'claimed' or actual.get('token') != token or actual.get('until', 0) <= now:
            raise RuntimeError('journal claim changed')
        return snap, actual['until']

    bucket = get_private_cloud_sync_bucket() if bucket is None else bucket
    extents = await run_blocking(storage_executor, repo.read_for_processing, bucket, uid, key, claimed)
    from utils.batch_pipeline import pendant_journal_shadow as shadow

    frames = sum(extent.count for extent, _ in extents)
    shadow.ranges('worker', 'verified_original', frames)
    store = AdmissionStore(repo, verify_claim, key.generation)
    store.claim_token = token
    store.work_ref = work
    if claimed.get('go_attempted'):
        # A committed manifest may outlive the edge response, enrollment or ramp.
        from utils.batch_pipeline.go_backfill import receipt

        prior = await run_blocking(storage_executor, receipt, uid, snapshot.id)
        if prior['found']:
            store.go_handle = prior['job_id']
    accepted = store.go_handle or await submit(uid, key, snapshot.id, extents, row['registered_at'], store)
    if accepted:

        def complete(tx):
            verify_claim(tx)
            tx.update(work, {'state': 'admitted', 'batch_job': store.go_handle or snapshot.id[:32]})
            if store.go_handle:
                # Keep the same erasable dispatch until projection and accounting finish.
                tx.update(snapshot.reference, {'go_handle': store.go_handle, 'available': time.time() + 30})
            else:
                tx.delete(snapshot.reference)

        await run_blocking(db_executor, repo.transaction, complete)
        shadow.ranges('worker', 'admitted', frames)


async def sweep(*, client=None, bucket=None, submit=admit):
    from database._client import get_data_plane_firestore_client
    from config.batch_pipeline_pendant_journal import stage_name

    client = await run_blocking(db_executor, get_data_plane_firestore_client) if client is None else client
    stage = stage_name()
    from database.pendant_journal_erasure import erase_owner

    from database.pendant_journal_queries import due_rows

    due = await run_blocking(db_executor, lambda: due_rows(erasure_queue(client, stage), time.time(), 8))
    for item in due:
        row = item.to_dict()
        try:
            await run_blocking(
                storage_executor,
                erase_owner,
                row['uid'],
                client=client,
                bucket=bucket,
                expected=row['generation'],
                stage=stage,
            )
        except Exception:
            import logging

            logging.getLogger(__name__).exception('event=pendant_journal_erasure_deferred')
    pending = await run_blocking(db_executor, lambda: due_rows(dispatch_queue(client, stage), time.time(), 16))
    errors = await asyncio.gather(
        *(process(client, stage, item, bucket=bucket, submit=submit) for item in pending), return_exceptions=True
    )
    return {'visited': len(pending), 'failed': sum(isinstance(e, BaseException) for e in errors)}
