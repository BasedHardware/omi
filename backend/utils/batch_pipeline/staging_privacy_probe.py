"""One-shot staging privacy qualification for one existing synthetic queue head."""

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import time

from config.batch_pipeline import Priority, scheduler_control_key
from config.firestore_read_levers import lever_enabled, lever_percent
from database import batch_privacy_write_cache as cache
from database.batch_pipeline_store import FirestoreStore, FirestoreTransaction, pull_operation
from omi_logging import configure_logging
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.scheduler import owner_key, stage_ready_lease
from utils.staging_fence import (
    PROD_JOBSTORE_NAMESPACE,
    STAGING_DATABASE,
    STAGING_DEPLOYMENT,
    STAGING_PROJECT,
    assert_staging_isolation,
    is_staging,
)

EXPECTED_DATABASE = f'projects/{STAGING_PROJECT}/databases/{STAGING_DATABASE}'
DEDICATED_REDIS = 'staging-sca3508-privacy-redis.staging.svc.cluster.local'
SYNTHETIC_OWNER = re.compile(r'sca3508-synthetic-[a-f0-9]{32}')


@dataclass(frozen=True)
class Manifest:
    owner_id: str
    queue_id: str
    job_id: str
    shard: str

    def __post_init__(self):
        if not isinstance(self.owner_id, str) or not SYNTHETIC_OWNER.fullmatch(self.owner_id):
            raise ValueError('manifest requires a reserved SCA-3508 synthetic owner')
        key = owner_key(self.owner_id)
        if (
            self.job_id != f'{self.owner_id}-ready'
            or self.shard != scheduler_control_key(key)
            or self.queue_id not in {f'{int(priority)}_{key}' for priority in Priority}
        ):
            raise ValueError('manifest job, queue and shard must belong to the exact synthetic owner')

    @classmethod
    def load(cls, path: Path) -> 'Manifest':
        with path.open('rb') as file:
            raw = file.read(4097)
        if len(raw) > 4096:
            raise ValueError('manifest exceeds 4096 bytes')
        return cls(**json.loads(raw))


def _checked_head(tx: FirestoreTransaction, manifest: Manifest, now: float) -> tuple[dict, dict]:
    queue = tx.get('queues', manifest.queue_id)
    if queue.get('head') != manifest.job_id or queue.get('tail') != manifest.job_id:
        raise ValueError('manifest queue must contain exactly its ready job')
    job = tx.get('jobs', manifest.job_id)
    key = owner_key(manifest.owner_id)
    priority = job.get('priority')
    available = job.get('available_at')
    generation = job.get('privacy_generation')
    if (
        job.get('state') != 'ready'
        or job.get('segment_id') != manifest.job_id
        or job.get('owner_id') != manifest.owner_id
        or job.get('owner_key') != key
        or type(priority) is not int
        or f'{priority}_{key}' != manifest.queue_id
        or job.get('next') != ''
        or job.get('token') != ''
        or type(job.get('attempt')) is not int
        or job['attempt'] != 0
        or type(generation) is not int
        or generation < 0
        or type(available) not in (float, int)
        or not 0 <= available <= now
        or job.get('requires_compute_admission') is not True
        or job.get('conversation_id') not in (None, f'{manifest.owner_id}-source')
        or job.get('capture_source_conversation_id')
        or job.get('source_conversation_ids')
        or job.get('source_alias_of')
        or job.get('shadow')
    ):
        raise ValueError('manifest job is not an eligible existing synthetic ready head')
    WorkItem.from_dict(job)
    for control_id in (manifest.shard, 'scheduler'):
        if any(manifest.queue_id in ring for ring in tx.get('control', control_id).get('rings', {}).values()):
            raise ValueError('synthetic queue must stay outside scheduler discovery')
    return queue, job


def _probe(tx: FirestoreTransaction, job: dict) -> None:
    ids = (job['conversation_id'],) if job.get('conversation_id') else ()
    tx._probe_write_privacy(job['owner_id'], ids, job['privacy_generation'])


def _shadow_matches(site: str) -> float:
    counter = cache.tokenless_shadow_counter(site, 'match')
    return next(
        sample.value for family in counter.collect() for sample in family.samples if sample.name.endswith('_total')
    )


def _run_scoped(store: FirestoreStore, manifest: Manifest) -> dict:
    def warm(tx: FirestoreTransaction) -> None:
        _, job = _checked_head(tx, manifest, time.time())
        _probe(tx, job)

    def lease(tx: FirestoreTransaction) -> int:
        now = time.time()
        queue, job = _checked_head(tx, manifest, now)
        before_probe = _shadow_matches('probe')
        _probe(tx, job)
        if _shadow_matches('probe') <= before_probe:
            raise RuntimeError('manifest probe did not compare a cached allow with live authority')
        queue.update(head='', tail='', deficit=0.0, continuing=False)
        stage_ready_lease(tx, manifest.queue_id, queue, job, now)
        # FirestoreTransaction.flush independently certifies the buffered
        # existing-ready-job lease using the normal lease-site privacy path.
        return job['attempt']

    store.run(warm)
    before = {site: _shadow_matches(site) for site in cache.SITES}
    with pull_operation('pull', manifest.shard):
        attempt = store.run(lease)
    return {
        'manifest': asdict(manifest),
        'database': store.client._database_string,
        'lease_count': 1,
        'attempt': attempt,
        'shadow_matches': {site: int(_shadow_matches(site) - before[site]) for site in cache.SITES},
    }


def _staging_store(manifest: Manifest) -> FirestoreStore:
    if not is_staging() or os.getenv('FIRESTORE_EMULATOR_HOST'):
        raise RuntimeError('qualification requires the real named staging Firestore database')
    assert_staging_isolation(force=True)
    if (
        os.getenv('BPP_WRITE_REDIS_HOST') != DEDICATED_REDIS
        or os.getenv('BPP_WRITE_REDIS_PORT') != '6379'
        or not os.getenv('BPP_WRITE_REDIS_PASSWORD')
        or os.getenv('REDIS_DB_HOST')
    ):
        raise RuntimeError('qualification requires the dedicated staging Redis service and credential')
    if not lever_enabled('bpp_tokenless_write_shadow', manifest.owner_id) or any(
        lever_percent(name)
        for name in (
            'bpp_tokenless_write_cache',
            'bpp_late_erasure_execute',
            'bpp_shared_owner_shadow',
            'privacy_checks_shadow',
        )
    ):
        raise RuntimeError('qualification requires a sampled write-shadow owner with enforcement and erasure off')
    store = FirestoreStore(PROD_JOBSTORE_NAMESPACE)
    if store.client._database_string != EXPECTED_DATABASE or getattr(store.client, '_emulator_host', None):
        raise RuntimeError('Firestore client is not bound to based-hardware-dev/staging')
    return store


def main() -> int:
    configure_logging('staging-privacy-probe', environment=STAGING_DEPLOYMENT, project=STAGING_PROJECT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    args = parser.parse_args()
    manifest = Manifest.load(args.manifest)
    receipt = _run_scoped(_staging_store(manifest), manifest)
    print(json.dumps(receipt, sort_keys=True))
    return 0 if all(receipt['shadow_matches'].values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
