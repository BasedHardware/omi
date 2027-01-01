#!/usr/bin/env python3
"""Loopback-only proof for import cancellation transactions.

FIRESTORE_EMULATOR_HOST=127.0.0.1:8085 PYTHONPATH=. .venv/bin/python \
    scripts/import_job_cancellation_emulator_test.py
Uses anonymous credentials and synthetic UUID job IDs; deletes only its own rows.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import import_jobs


def main() -> None:
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if urlsplit('http://' + host).hostname not in {'127.0.0.1', 'localhost', '::1'}:
        raise RuntimeError('A loopback FIRESTORE_EMULATOR_HOST is required')
    client = firestore.Client(project='demo-omi-import-cancel', credentials=AnonymousCredentials())
    import_jobs.db = client
    refs = []

    def job():
        ref = client.collection('import_jobs').document('cancel-qa-' + uuid4().hex)
        ref.create({'status': 'pending', 'synthetic_control': 'keep'})
        refs.append(ref)
        return ref

    try:
        active = job()
        ready = Barrier(2)

        def claim(worker_id):
            ready.wait(timeout=5)
            return import_jobs.update_import_job_unless_cancelled(
                active.id, {'status': 'processing', 'worker_id': worker_id}
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(claim, 'worker-a'), pool.submit(claim, 'worker-b')
            outcomes = [a.result(timeout=15), b.result(timeout=15)]
        assert sum(outcomes) == 1, outcomes
        owner = active.get().to_dict()['worker_id']
        assert owner == ('worker-a' if outcomes[0] else 'worker-b')
        print('PASS concurrent claims: exactly one owner')

        assert import_jobs.cancel_import_job_if_active(active.id, firestore_client=client)
        assert active.get().to_dict()['cancellation_pending'] is True
        progress = {'processed_files': 3, 'conversations_created': 2, 'conversations_skipped': 1}
        assert not import_jobs.settle_import_job_cancellation(active.id, 'stale-worker', progress)
        assert not import_jobs.update_import_job_unless_cancelled(active.id, {'status': 'completed'})
        assert active.get().to_dict()['cancellation_pending'] is True
        assert import_jobs.settle_import_job_cancellation(active.id, owner, progress)
        settled = active.get().to_dict()
        assert settled == {
            'status': 'cancelled',
            'synthetic_control': 'keep',
            'worker_id': owner,
            'error': 'Cancelled by user',
            'cancellation_pending': False,
            **progress,
        }
        assert not import_jobs.settle_import_job_cancellation(active.id, owner, {'processed_files': 99})
        assert active.get().to_dict() == settled
        print('PASS cancelled worker: atomic final counters, stale owner/repeated acknowledgement rejected')

        pending = job()
        assert import_jobs.cancel_import_job_if_active(pending.id, firestore_client=client)
        assert not import_jobs.update_import_job_unless_cancelled(
            pending.id, {'status': 'processing', 'worker_id': 'late-worker'}
        )
        assert pending.get().to_dict()['cancellation_pending'] is False
        assert import_jobs.unclaimed_import_upload_can_be_released(pending.id)
        assert not import_jobs.unclaimed_import_upload_can_be_released(active.id)
        print('PASS pre-start cancellation: cannot start; only unclaimed upload is releasable')

        running = job()
        assert import_jobs.update_import_job_unless_cancelled(
            running.id, {'status': 'processing', 'worker_id': 'real-owner'}
        )
        assert not import_jobs.update_import_job_unless_cancelled(
            running.id, {'status': 'failed'}, worker_id='stale-worker'
        )
        assert running.get().to_dict()['status'] == 'processing'
        print('PASS stale failure: active owner remains processing')
    finally:
        for ref in refs:
            ref.delete()
        client.close()


if __name__ == '__main__':
    main()
