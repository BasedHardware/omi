"""Evaluate actual quiet jobs at their first two due times without dispatching."""
import asyncio
import hashlib
from unittest.mock import patch

from live import main, record, cid, here, compact
from database import conversation_quiet_checks as checks


async def quiet(db, url):
    cases = []
    for i, mode in enumerate(('speech', 'silence')):
        trace = await record(db, url, i, '{}', mode)
        end = trace['end']
        uid = end['session']['uid']
        job_id = 'quiet-' + hashlib.sha256((uid + '\0' + cid).encode()).hexdigest()
        ref = db.collection('conversation_finalization_jobs').document(job_id)
        job, wakes = end['quiet'], []
        for _ in range(2):
            now = job['due_at']
            with patch.object(checks, '_now', return_value=now):
                result = checks.evaluate_quiet_check(job_id, job['dispatch_generation'], firestore_client=db)
            job = ref.get().to_dict()
            assert job['uid'] == uid and job['created_at'] == end['quiet']['created_at']
            assert job['updated_at'] == now
            fields = dict(job, uid='owner', created_at='created', updated_at='wake')
            if 'reconcile_after_at' in job:
                assert job['due_at'] == job['reconcile_after_at']
                expected = end['session']['lease_expires_at']
                if job['due_at'] == expected:
                    due = 'lease'
                else:
                    due = (job['due_at'] - now).total_seconds()
                fields.update(due_at=due, reconcile_after_at=due)
            for name in ('expires_at', 'due_at'):
                if hasattr(fields.get(name), 'timestamp'):
                    fields[name] = (fields[name] - now).total_seconds()
            wakes.append(dict(status=result['status'], job=fields))
            if result['status'] != 'deferred':
                break
        cases.append(dict(mode=mode, wakes=wakes))
    here.joinpath('quiet.json').write_bytes(compact(cases) + b'\n')


asyncio.run(main(quiet))
