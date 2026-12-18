"""Page custody. Only the existing coordinator can apply coverage or advance a generation."""

from dataclasses import dataclass

from config import record_partial
from config.audio_archive import derived_audio_bucket
from config.record_wal_storage import canonical_regional_bucket
from utils.batch_pipeline import go_native_record as native
from utils.batch_pipeline.source_audio import read_reference
from utils.executors import db_executor, run_blocking
from utils.other.storage import private_cloud_sync_bucket


@dataclass(frozen=True)
class Page:
    content: str
    barrier: dict
    run: dict


def valid_claim(tx, job, row, page, content, barrier):
    from utils.batch_pipeline.record_partial import page_content

    uid = job['owner_id']
    mark = barrier.get('record_audio_partial') or {}
    if (
        not record_partial.workerd_enabled()
        or not job.get('partial_coordinator')
        or job.get(native.MARKER)
        or job.get('partial_retry')
        or job.get('lease_recovery')
        or job.get('partial_run') != page.run
        or page.run.get('complete')
        or mark.get('generation') != page.run['generation']
        or page_content(page.run) != content
        or page.barrier != barrier
        or row.get('server_batch_only')
        or row.get('data_protection_level') not in {None, 'standard', 'enhanced'}
        or tx.get('content', f"{uid}/{job['record_content_id']}")
    ):
        return False
    tx.check_privacy(uid, (job['conversation_id'],), expected_generation=job['privacy_generation'])
    return True


async def route(store, pending, current, units, page, client, artifacts, now):
    uid = pending['owner_id']
    if not native.external_native_record_enabled(uid) or pending.get('lease_recovery'):
        return None
    allowed = {private_cloud_sync_bucket, derived_audio_bucket(), canonical_regional_bucket()}
    key = artifacts.key_for_owner(uid)

    def read(ref):
        return read_reference(client, ref, uid, pending['conversation_id'], allowed, key, source_metadata=True)

    return await native.route(store, pending, current, units, read, page=page, now=now)


def release(store, pending, content, token, now, *, refused=False, status=None):
    """CAS terminal evidence. Only failed indices may enter the reserved Python fallback."""
    uid, segment = pending['owner_id'], pending['segment_id']
    key = f'{uid}/{content}'

    def body(tx):
        job = tx.get('jobs', segment)
        fence = tx.get('content', key)
        if (
            job.get('go_partial_page') != content
            or job.get('state') != 'record_pending'
            or fence.get('partial_content') != content
            or fence.get('claim_token') != token
            or not native.go_owned(fence)
        ):
            return
        keys = fence['page_keys']
        if refused:
            if fence.get('submit_state') != 'submitting':
                return
            failed = keys
        else:
            if status is None:
                return
            failed = status.get('failed_page_keys', [])
            if (
                status.get('job_id') != fence['job_id']
                or status.get('total_segments') != len(keys)
                or status.get('processed_segments') != len(keys)
                or status.get('failed_segments') != len(failed)
                or status.get('successful_segments') != len(keys) - len(failed)
                or len(set(failed)) != len(failed)
                or not set(failed).issubset(keys)
                or status.get('status')
                != ('completed' if not failed else 'failed' if len(failed) == len(keys) else 'partial_failure')
            ):
                return
        job.pop('go_partial_page')
        job['available_at'] = now
        if failed:
            job['partial_retry'] = {
                'content': content,
                'indices': [i for i, k in enumerate(keys) if k in failed],
                'handle': fence['job_id'],
            }
            tx.put('content', key, {})
        else:
            tx.put('content', key, {**fence, 'status': 'completed'})
        tx.put('jobs', segment, job)

    store.run(body)
