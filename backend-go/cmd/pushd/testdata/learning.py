"""Compare direct 105 work and task deliveries against the emulator's speaker ledger."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx


async def learning():
    from database import speaker_learning_jobs as jobs
    from database.account_deletion_marker import account_deletion_document
    from fastapi import FastAPI
    from routers import speaker_learning_tasks as receiver
    from utils import speaker_learning_jobs as runner

    app = FastAPI()
    app.include_router(receiver.router)
    app.dependency_overrides[receiver._verify_learning_task] = lambda: None
    db = jobs.get_firestore_client()
    rows = []
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)

    async def execute(uid, cid, job):
        calls.append([job['person_id'], job['segment_ids'], job.get('sample_rate')])
        return 'no_audio' if cid == 'retry' and now == base else 'stored'

    def snapshot(owner, cid):
        ledger = jobs.jobs_ref(owner, cid).get().to_dict() or {}
        state = list(ledger.get('jobs', {}).values())
        for job in state:
            for key in ['created_at', 'expires_at', 'next_attempt_at', 'lease_until']:
                if job.get(key):
                    job[key] = (job[key] - base).total_seconds()
        return dict(ledger=state, calls=calls.copy())

    with patch.object(jobs, '_now', lambda: now), patch.object(runner, '_execute_job', execute), \
            patch.object(receiver, 'schedule_completed_identity_retries', return_value=None):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://sync') as client:
            for cid in ['ready', 'retry', 'other-person', 'missing-person', 'missing', 'deleted', 'locked',
                        'discarded', 'disabled', 'owner', 'deleting']:
                direct = []
                for mode in ['direct', 'tasks']:
                    uid = f'learning-{cid}-{mode}'
                    now = base
                    calls = []
                    owner = db.collection('users').document(uid)
                    owner.set({'uid': uid, 'save_other_voice_profiles': cid != 'disabled'})
                    if cid == 'deleting':
                        account_deletion_document(uid).set({'wipe_status': 'in_progress'})
                    if cid != 'missing-person':
                        owner.collection('people').document('p').set({'id': 'p', 'name': 'Person'})
                    if cid != 'missing':
                        segment = dict(id='s1', text='one two three', start=0., end=3., speaker='SPEAKER_01',
                                       person_id='q' if cid == 'other-person' else 'p', is_user=cid == 'owner')
                        owner.collection('conversations').document(cid).set(dict(
                            id=cid, status='completed', transcript_segments=[segment], deleted=cid == 'deleted',
                            is_locked=cid == 'locked', discarded=cid == 'discarded'))
                    if mode == 'direct' and cid == 'deleting':
                        continue
                    for n, kind in enumerate(['learn', 'learn', 'retry', 'retry'] if cid in ('ready', 'retry') else ['learn']):
                        if kind == 'retry':
                            now = base + timedelta(seconds=5 if n == 2 else 31)
                        task = dict(v=1, kind=kind, uid=uid, conversation_id=cid)
                        if kind == 'learn':
                            task.update(person_id='p', segment_ids=['s1'], sample_rate=16000)
                        if mode == 'direct':
                            if kind == 'learn':
                                await runner.run_authorized_person_learning(uid, 'p', cid, ['s1'], sample_rate=16000)
                            else:
                                await runner.run_speaker_learning_jobs(uid, cid)
                            direct.append(snapshot(owner, cid))
                            continue
                        response = await client.post('/v1/speaker-learning-jobs/run', json=task)
                        state = snapshot(owner, cid)
                        if cid == 'retry' and n == 2:
                            assert response.status_code == 503 and response.json()['outcome'] == 'pending'
                        if cid == 'retry' and n == 3:
                            assert state['ledger'][0]['last_outcome'] == 'stored'
                        if cid == 'deleting':
                            assert response.json()['outcome'] == 'account_blocked' and state == dict(ledger=[], calls=[])
                        else:
                            assert state == direct[n], (state, direct[n])
                        if n == 0 and cid in ('ready', 'retry'):
                            assert state['calls'] == [['p', ['s1'], 16000]]
                        rows.append(dict(task=task, code=response.status_code, outcome=response.json()['outcome'], then=state))

            for patch_fields in [dict(person_id='.'), dict(person_id='x/y'), dict(uid=' '), dict(conversation_id='..'),
                                 dict(segment_ids=['日' * 43]), dict(segment_ids=['']), dict(segment_ids=[]),
                                 dict(sample_rate=7999), dict(sample_rate=48001)]:
                task = dict(v=1, kind='learn', uid='u', conversation_id='c', person_id='p', segment_ids=['s'], sample_rate=8000)
                task.update(patch_fields)
                response = await client.post('/v1/speaker-learning-jobs/run', json=task)
                assert response.status_code == 200 and response.json()['outcome'] == 'invalid_payload'
                rows.append(dict(task=task, code=response.status_code, outcome='invalid_payload'))
    return rows
