"""Durable raw-upload custody before unit admission, with per-upload receipts.

The narrow first cohort is ordinary batch uploads to one explicit target,
with a recording identity, known supported language, no alternate decoder,
no coverage claims or early capture clocks, no provider/BYOK/native record.
Everything else takes existing per-upload admission. No encoded audio is
concatenated: the sealed raw files use the existing canonical decoder.
"""

from dataclasses import replace
import base64
import hashlib
import json
import math
from pathlib import Path
import tempfile
import time

from prometheus_client import Counter, Gauge, Histogram

from config import batch_pipeline_coalescing as config
from config.policy import BatchUnitPolicy
from database import batch_pipeline_coalescing as rows
from database.batch_pipeline_coalescing_identity import compatibility_key, digest
from database.batch_pipeline_leader import LeaseLost
from utils.batch_pipeline import go_session
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.go_transport import AdmissionFailure
from config.request_clock import context_fields
from utils.batch_pipeline.capture_decode import decode_units
from utils.batch_pipeline.scheduler import owner_key
from utils.executors import batch_serving_executor, db_executor, run_blocking, storage_executor, sync_executor
from utils.observability.fallback import record_fallback
from utils.sync import capture_receipt_telemetry, designed_refusal

EVENTS = Counter('omi_batch_upload_coalescing_total', 'Pre-unit custody outcomes; no identities', ['outcome'])
SCAN_EVENTS = Counter('omi_batch_upload_coalescing_scan_total', 'Strict scan outcomes; no identities', ['outcome'])
SCAN_SECONDS = Histogram('omi_batch_upload_coalescing_scan_seconds', 'Leader scan pass duration including group IO')
SCAN_SUCCESS = Gauge('omi_batch_upload_coalescing_scan_last_success_seconds', 'Last completed healthy leader scan')

_GO_STATUS_FALLBACK_REASONS = {
    AdmissionFailure.PREFLIGHT: 'unconfigured',
    AdmissionFailure.TIMEOUT: 'timeout',
    AdmissionFailure.CONNECT: 'connection_error',
    AdmissionFailure.TRANSPORT: 'connection_error',
    AdmissionFailure.IDENTITY: 'auth_error',
    AdmissionFailure.UNAUTHORIZED: 'auth_error',
    AdmissionFailure.FORBIDDEN: 'auth_error',
    AdmissionFailure.HTTP: 'http_error',
    AdmissionFailure.RECEIPT_BODY: 'malformed',
    AdmissionFailure.RECEIPT_MISMATCH: 'malformed',
}


def queued(member):
    return {
        'job_id': member['job_id'],
        'status': 'queued',
        'lane': member['lane'],
        'total_files': member['files'],
        'total_segments': 0,
        'processed_segments': 0,
        'successful_segments': 0,
        'failed_segments': 0,
        'errors': [],
        'result': None,
        'poll_after_ms': 3000,
    }


def member_status(store, uid, intake, read_status):
    if not intake.get('coalesce_group'):
        return None
    if intake['owner_id'] != uid:
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail='Not authorized to view this sync job')
    store.run(lambda tx: rows.authorize(tx, intake))
    content = store.run(lambda tx: tx.get('content', f"{uid}/{intake['content_id']}"))
    from database.sync_ledger import is_valid_completed_sync_content_result

    if content.get('status') == 'completed' and is_valid_completed_sync_content_result(content.get('result')):
        return {
            **queued(intake),
            'status': 'completed',
            'result': content['result'],
            'completed_at': content.get('completed_at'),
            'total_segments': intake['original_units'],
            'processed_segments': intake['original_units'],
            'successful_segments': intake['original_units'],
            'poll_after_ms': 0,
        }
    if not intake.get('coalesce_target'):
        return queued(intake)
    if go_session.is_handle(intake['coalesce_target']):
        reason = 'input_missing'  # Go answered that it has no such job
        try:
            status = go_session.status(uid, intake['coalesce_target'])
        except go_session.GoAdmissionUnavailable as error:
            reason = _GO_STATUS_FALLBACK_REASONS.get(error.reason, 'unavailable')
            status = None
        if status is not None:
            return {**status, 'job_id': intake['job_id']}
        # The client keeps polling a queued answer, so a lost or unreadable status must show here.
        record_fallback(
            component='sync_dispatch', from_mode='go_status', to_mode='queued', reason=reason, outcome='degraded'
        )
        return queued(intake)
    status = read_status(store, uid, intake['coalesce_target'])
    if status is None:
        return queued(intake)
    # Completion is conservative: ALL group siblings must complete before
    # any member releases phone custody. Each member still has its own handle.
    complete = status['status'] == 'completed'
    result = status.get('result') if complete else None
    if result is not None:
        result = {**result, 'total_segments': intake['original_units']}
        rows.checkpoint_completion(store, intake, result, time.time(), completed_at=status.get('completed_at'))
    return {
        **status,
        'job_id': intake['job_id'],
        'total_files': intake['files'],
        'total_segments': intake['original_units'],
        'processed_segments': intake['original_units'] if complete else 0,
        'successful_segments': intake['original_units'] if complete else 0,
        'failed_segments': intake['original_units'] if status['status'] == 'failed' else 0,
        'result': result,
    }


def _pack(paths, arguments):
    if len(json.dumps(arguments, allow_nan=False).encode()) > 64 * 1024:
        return None
    files = []
    size = 0
    for path in paths:
        name = Path(path).name
        if name != str(name) or '/' in name or '\\' in name or not name.endswith('.bin'):
            raise ValueError('bounded original upload basename required')
        with open(path, 'rb') as source:
            data = source.read(config.MAX_MEMBER_BYTES + 1)
        size += len(data)
        if size > config.MAX_MEMBER_BYTES:
            return None
        files.append(
            {'name': name, 'body': base64.b64encode(data).decode(), 'sha256': hashlib.sha256(data).hexdigest()}
        )
    if not 0 < len(files) <= config.MAX_FILES or len({f['name'] for f in files}) != len(files):
        return None
    # The existing decoder consumes its .bin inputs. Inspect private copies so
    # a declined hold or a failed commit can still use the original admission.
    with tempfile.TemporaryDirectory(prefix='batch-hold-inspect-') as directory:
        copied = []
        source_frames = 0
        for file in files:
            path = Path(directory) / file['name']
            original = base64.b64decode(file['body'], validate=True)
            path.write_bytes(original)
            # Source admission denominator excludes decoder-inserted gap
            # silence. Count each original file's canonical samples ONCE,
            # independently of either the baseline or grouped unit packing.
            single = decode_units([str(path)])
            try:
                source_frames += sum(round(unit.duration_seconds * 16000) for unit in single)
            finally:
                single.close()
            path.write_bytes(original)
            copied.append(str(path))
        iterator = decode_units(copied)
        try:
            spans = [(unit.capture_at, unit.duration_seconds) for unit in iterator]
        finally:
            iterator.close()
    if not spans or sum(d for _, d in spans) > config.MAX_AUDIO_SECONDS:
        return None
    start, end = min(s for s, _ in spans), max(s + d for s, d in spans)
    if not all(math.isfinite(v) for v in (start, end)):
        return None
    body = json.dumps({'files': files, 'arguments': arguments}, allow_nan=False, separators=(',', ':')).encode()
    return (
        body,
        len(body),
        start,
        end,
        sum(d for _, d in spans),
        len(spans),
        [digest(f['name']) for f in files],
        source_frames,
    )


async def offer(store, artifacts, seed, *, arguments, context, language, policy, now=None):
    """Hold a non-recording sync upload after route and privacy selection."""
    if not config.enabled():
        return None
    now = time.time() if now is None else now
    upload_context = arguments.get('intake_context') or {}
    if upload_context.get('end_id'):
        return None
    session = upload_context.get('recording_session_id')
    if not (
        arguments['conversation_id']
        and arguments['client_device_id']
        and isinstance(session, str)
        and 0 < len(session) <= 128
        and language
        and not arguments.get('byok_enabled')
        and not upload_context.get('capture_evidence_claims')
        and not upload_context.get('capture_received_at')
    ):
        return None
    packed = await run_blocking(
        sync_executor, _pack, arguments['paths'], {k: v for k, v in arguments.items() if k != 'paths'}
    )
    if packed is None:
        EVENTS.labels(outcome='bounded_bypass').inc()
        return None
    body, size, start, end, seconds, unit_count, filenames, source_frames = packed
    hold = config.window_seconds(
        upload_context.get('upload_entitlement', 'unknown'),
        backlog=arguments['lane'] == 'backfill' or int(seed.priority) != 0,
    )
    if hold <= 0:
        return None
    # This source item is a deletion-outbox identity, never a scheduler job.
    item = replace(
        seed,
        segment_id=await run_blocking(sync_executor, digest, ['held-source', arguments['content_id']]),
        capture_at=start,
        duration_seconds=seconds,
        privacy_generation=context.generation,
    )
    uri = await run_blocking(storage_executor, artifacts.stage_audio, item, body, record_origin=False)
    member = {
        'owner_id': arguments['uid'],
        'owner_key': owner_key(arguments['uid']),
        'conversation_id': arguments['conversation_id'],
        'privacy_generation': context.generation,
        'content_id': arguments['content_id'],
        'job_id': 'bp_' + arguments['job_id'],
        'item': replace(item, audio_uri=uri).to_dict(include_nulls=True),
        'uri': uri,
        'bytes': size,
        'files': len(arguments['paths']),
        'filenames': filenames,
        'seconds': seconds,
        'start': start,
        'end': end,
        'original_units': unit_count,
        'source_frames': source_frames,
        'source_sample_rate': 16000,
        'lane': arguments['lane'],
        'hold_seconds': hold,
        'accepted_at': now,
        **context_fields(upload_context),
        'policy': policy.to_dict(),
        'language': language,
    }
    # Metadata is hashed for identity; private context remains encrypted in body.
    key = await run_blocking(
        sync_executor,
        compatibility_key,
        arguments,
        privacy_level=context.level,
        generation=context.generation,
        language=language,
        policy_id=policy.policy_id,
        priority=seed.priority,
    )
    admitted = await run_blocking(db_executor, rows.enqueue, store, member, key, now)
    if admitted == 'wait':
        from fastapi.responses import JSONResponse

        # Intentional coalescing wait: bounded reason for the rollout guard. It shares
        # the sync_batch_unavailable code with admission failures, which stay unmarked.
        designed_refusal.mark_designed_refusal('coalescing_wait')
        response = JSONResponse(
            status_code=503,
            headers={'Retry-After': '1'},
            content={'code': 'sync_batch_unavailable', 'detail': 'Retain local audio'},
        )
        capture_receipt_telemetry.mark(response, reason='sync_batch_unavailable', branch='coalescing_wait')
        return response
    if admitted is None:
        EVENTS.labels(outcome='quota_bypass').inc()
        return None
    # A racing prior content owner must be answered through its existing status,
    # never represented as our newly held receipt.
    from utils.batch_pipeline.intake import durable_status, start_response

    status = await run_blocking(db_executor, durable_status, store, arguments['uid'], admitted)
    if status is None:
        raise ValueError('coalescing receipt unavailable')
    EVENTS.labels(outcome='accepted').inc()
    return start_response(status)


def _unpack(body, directory):
    package = json.loads(body)
    paths = []
    size = 0
    for file in package['files']:
        name = file['name']
        if (
            not isinstance(name, str)
            or Path(name).name != name
            or '/' in name
            or '\\' in name
            or not name.endswith('.bin')
        ):
            raise ValueError('invalid held upload path')
        data = base64.b64decode(file['body'], validate=True)
        size += len(data)
        if size > config.MAX_MEMBER_BYTES or hashlib.sha256(data).hexdigest() != file['sha256']:
            raise ValueError('held upload size or hash mismatch')
        path = Path(directory) / name
        with path.open('xb') as target:
            target.write(data)
        paths.append(str(path))
    if not 0 < len(paths) <= config.MAX_FILES:
        raise ValueError('invalid held file count')
    return package['arguments'], paths


async def drain_group(store, artifacts, group_id, *, admit_upload=None, now=None, scan=None):
    if admit_upload is None:
        from utils.batch_pipeline.intake import accept_upload

        admit_upload = accept_upload
    clock = time.time if now is None else lambda: now
    group = await run_blocking(
        db_executor, rows.claim, store, group_id, clock(), producer_enabled=config.enabled(), scan=scan
    )
    if group is None:
        return False
    EVENTS.labels(outcome='claimed').inc()
    # Temporary files are reconstructible copies of the encrypted, generation-
    # pinned originals. A crash leaves sources and the sealed membership intact.
    directory = tempfile.TemporaryDirectory(prefix='batch-coalesce-')
    try:
        # A handback can put Go's receipt at a held upload's content id. Go transcribes that upload.
        held_by_go = await run_blocking(db_executor, rows.go_receipts, store, group)
        targets = [held_by_go.get(member['content_id']) for member in group['members']]
        uploads = []
        for index, member in enumerate(group['members']):
            if targets[index]:
                continue
            item = WorkItem.from_dict(member['item'])
            body = await run_blocking(storage_executor, artifacts.fetch_audio, item)
            destination = Path(directory.name) / str(index)
            await run_blocking(storage_executor, destination.mkdir)
            arguments, paths = await run_blocking(batch_serving_executor(), _unpack, body, destination)
            uploads.append((arguments, paths))
        admitted = []
        batches = [uploads] if group['mode'] == 'merged' else [[upload] for upload in uploads]
        for batch in batches:
            args = dict(batch[0][0])
            args['paths'] = [path for _, paths in batch for path in paths]
            if group['mode'] == 'merged':
                content = await run_blocking(batch_serving_executor(), digest, [group['id'], 'merged'])
                args.update(job_id=content, content_id=content)
                arms = {(original.get('intake_context') or {}).get('silence_arm') for original, _ in batch}
                args['intake_context'] = {
                    **(args.get('intake_context') or {}),
                    **({'silence_arm': 'unknown'} if len(arms) > 1 else {}),
                    'filenames': [Path(p).name for p in args['paths']],
                    'raw_capture_paths': list(
                        dict.fromkeys(
                            path
                            for original, _ in batch
                            for path in ((original.get('intake_context') or {}).get('raw_capture_paths') or [])
                        )
                    ),
                }
            args.update(
                policy=BatchUnitPolicy.from_dict(group['members'][0]['policy']),
                vendor_table=False,
                _coalescing_group=group,
            )
            response = await admit_upload(**args)
            if response is None or response.status_code != 202:
                raise ValueError('held upload admission remains uncommitted')
            target = json.loads(bytes(response.body))['job_id']
            admitted.extend([target] * len(batch))
        remaining = iter(admitted)
        targets = [target or next(remaining) for target in targets]
        await run_blocking(db_executor, rows.finish, store, group, targets, clock(), held_by_go=held_by_go)
        EVENTS.labels(outcome='drained_merged' if group['mode'] == 'merged' else 'drained_individual').inc()
        return True
    finally:
        await run_blocking(storage_executor, directory.cleanup)


async def drain(store, *, leader):
    # Election remains active OFF: accepted holds still require compatible draining.
    if not await run_blocking(db_executor, leader.acquire):
        return
    scan = leader.guard()
    started = time.monotonic()
    try:
        await _drain_scan(store, scan)
    except LeaseLost:
        SCAN_EVENTS.labels(outcome='ownership_lost').inc()
    except Exception:
        SCAN_EVENTS.labels(outcome='failed').inc()
        raise
    finally:
        SCAN_SECONDS.observe(time.monotonic() - started)


async def _drain_scan(store, scan):
    from utils.batch_pipeline.artifact_policy import artifacts_for

    enabled = config.enabled()
    epoch, after = await run_blocking(db_executor, rows.scan_position, store, scan=scan)
    page = await run_blocking(
        db_executor, lambda: rows.due(store.client, store.namespace, time.time(), producer_enabled=enabled, after=after)
    )
    SCAN_EVENTS.labels(outcome='query_completed').inc()
    if page or after is not None:
        await run_blocking(db_executor, rows.advance_scan, store, epoch, page[-1] if page else None, scan=scan)
        SCAN_EVENTS.labels(outcome='cursor_advanced').inc()
    if page:
        artifacts = await run_blocking(storage_executor, artifacts_for, store)
        failed = False
        for entry in page:
            try:
                await drain_group(store, artifacts, entry['id'], scan=scan)
            except LeaseLost:
                raise
            except Exception as error:
                failed = True
                import logging

                EVENTS.labels(outcome='drain_retry').inc()
                logging.getLogger(__name__).warning(
                    'event=batch_coalescing outcome=retry exception_type=%s', type(error).__name__
                )
        if failed:
            SCAN_EVENTS.labels(outcome='group_retry').inc()
            return
    await run_blocking(db_executor, rows.note_scan, store, producer_enabled=enabled, scan=scan)
    SCAN_EVENTS.labels(outcome='success').inc()
    SCAN_SUCCESS.set(time.time())
