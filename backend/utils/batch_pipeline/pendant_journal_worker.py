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

    def __init__(self, repo, verify_claim):
        namespace = 'batch_pipeline_' + repo.stage
        from utils.sync.stage import current_stage

        if current_stage() in ('local', 'offline'):
            namespace = 'batch_pipeline_test_pendant_journal'
        super().__init__(namespace, firestore_client=repo.client)
        self.verify_claim = verify_claim

    def run(self, body, *, before_attempt=None):
        def fenced(view):
            self.verify_claim(view.transaction)
            return body(view)

        return super().run(fenced, before_attempt=before_attempt)


def units(source, extents, registered_at, max_seconds):
    from utils.batch_pipeline.audio import audio_unit
    from utils.sync.files import _get_opus_decoder_class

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
            decoder = _get_opus_decoder_class()(16000, 1)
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
    from dataclasses import replace
    from config.policy.batch import resolve_batch_policy
    from utils.batch_pipeline.intake import accept_upload, JOB_PREFIX
    from starlette.responses import JSONResponse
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
            policy=replace(resolve_batch_policy(uid), batch_enabled=True),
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
    body = json.loads(response.body)
    return response.status_code in (200, 202) and body.get('job_id') == JOB_PREFIX + work_id[:32]


async def process(client, stage, snapshot, *, bucket=None, submit=admit):
    from utils.batch_pipeline.pendant_journal_service import repository
    from utils.other.storage import get_private_cloud_sync_bucket

    row = snapshot.to_dict()
    uid = row['uid']
    repo = repository(uid, client)
    if repo.stage != stage:
        return
    owner, device, epoch, generation, page = row['key']
    key = Key(owner, Source(device, epoch), generation, page)
    token = token_hex(16)

    def reserve(tx):
        snap = snapshot.reference.get(transaction=tx)
        record = snap.to_dict()
        now = snap.read_time.timestamp()
        if not record or record.get('key') != key.payload or record.get('available', 0) > now:
            return False
        tx.update(snapshot.reference, {'available': now + 120})
        return True

    if not await run_blocking(db_executor, repo._tx, reserve):
        return
    claimed = await run_blocking(db_executor, repo.claim_work, key, snapshot.id, token, 120)
    if not claimed:
        return
    work = repo._owner(key).collection('pendant_journal_work').document(snapshot.id)

    def verify_claim(tx):
        now = repo._check(tx, key).read_time.timestamp()
        actual = work.get(transaction=tx).to_dict() or {}
        if actual.get('state') != 'claimed' or actual.get('token') != token or actual.get('until', 0) <= now:
            raise RuntimeError('journal claim changed')

    bucket = get_private_cloud_sync_bucket() if bucket is None else bucket
    extents = await run_blocking(storage_executor, repo.read_for_processing, bucket, uid, key, claimed)
    from utils.batch_pipeline import pendant_journal_shadow as shadow

    frames = sum(extent.count for extent, _ in extents)
    shadow.ranges('worker', 'verified_original', frames)
    store = AdmissionStore(repo, verify_claim)
    accepted = await submit(uid, key, snapshot.id, extents, row['registered_at'], store)
    if accepted:

        def complete(tx):
            verify_claim(tx)
            tx.update(work, {'state': 'admitted', 'batch_job': snapshot.id[:32]})
            tx.delete(snapshot.reference)

        await run_blocking(db_executor, repo._tx, complete)
        shadow.ranges('worker', 'admitted', frames)


async def sweep(*, client=None, bucket=None, submit=admit):
    from database._client import get_data_plane_firestore_client
    from utils.batch_pipeline.pendant_journal_service import stage_name
    from google.cloud.firestore_v1.base_query import FieldFilter

    client = get_data_plane_firestore_client() if client is None else client
    stage = stage_name()
    from database.pendant_journal_erasure import erase_owner

    queue = dispatch_queue(client, stage)
    erasures = erasure_queue(client, stage)
    due = await run_blocking(
        db_executor,
        lambda: list(
            erasures.where(filter=FieldFilter('available', '<=', time.time())).order_by('available').limit(8).stream()
        ),
    )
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
    pending = await run_blocking(
        db_executor,
        lambda: list(
            queue.where(filter=FieldFilter('available', '<=', time.time())).order_by('available').limit(16).stream()
        ),
    )
    errors = await asyncio.gather(
        *(process(client, stage, item, bucket=bucket, submit=submit) for item in pending), return_exceptions=True
    )
    return {'visited': len(pending), 'failed': sum(isinstance(e, BaseException) for e in errors)}
