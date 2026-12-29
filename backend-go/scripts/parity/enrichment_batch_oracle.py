"""Replay a first session summary and a version-bound eager wake on loopback Firestore."""

import argparse
import json
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from enrichment_gateway_oracle import (
    OWNER,
    ROOT,
    AnonymousCredentials,
    FirestoreEnrichmentOutbox,
    _client,
    firestore,
    key,
    measure,
    outbox,
    privacy,
)

CID = 'fixture-sync'
TOKEN = 'b' * 32


def replay(db, eager, *, authority=None):
    user = db.collection('users').document(OWNER)
    user.set(dict(data_protection_level='standard', private_cloud_sync_enabled=True))
    source = user.collection('conversations').document(CID)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    row = dict(
        uid=OWNER,
        id=CID,
        status='completed' if eager else 'processing',
        language='en',
        source='omi',
        private_cloud_sync_enabled=True,
        data_protection_level='standard',
        record_lane_owner='batch_live_v1',
        sync_batch_session_id='fixture-session',
        sync_batch_session_revision=1,
        sync_content_revision=1,
        created_at=now - timedelta(minutes=1),
        started_at=now - timedelta(minutes=1),
        finished_at=now,
        has_content=True,
        summary_title_provenance='server_minimum',
        structured=dict(title='Stand-in', title_provenance='server_minimum'),
        transcript_segments=[
            dict(
                id='s0',
                text='We agreed to ship the amber sample on Tuesday.',
                speaker_id=3,
                is_user=False,
                start=0,
                end=1,
            )
        ],
    )
    notes = dict(title='Amber sample', overview='Ship on Tuesday.', action_items=[dict(description='Ship sample')])
    if eager:
        row.update(structured=notes, summary_completed_at=now)
    if authority:
        authority.seed(user, row)
    source.set(row)
    task = db.collection(outbox.COLLECTION).document(key(OWNER, CID + ('\0effects' if eager else '')))
    wake = dict(
        uid=OWNER,
        conversation_id=CID,
        document_id=task.id,
        task_token=TOKEN,
        version=1,
        language='en',
        effects_only=eager,
        due_at=now.timestamp(),
        task_due_at=now.timestamp(),
        summary_lane='batch',
    )
    if eager:
        wake.update(go_eager_version=1, go_eager_revision=1, immediate=True)
    else:
        wake.update(
            go_session_summary='fixture-session',
            summary_repair=False,
            first_pending_at=now.timestamp(),
            latest_pending_at=now.timestamp(),
            dormant=False,
            lease_until=0,
        )
    task.set(wake)
    calls = []
    with ExitStack() as stack:

        def replace(module, name, value):
            stack.enter_context(patch.object(module, name, value))

        replace(_client, '_firestore_client', db)
        replace(_client, '_data_plane_firestore_client', db)
        replace(privacy, 'lever_enabled', lambda *a: False)
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from routers import enrichment as route
        from utils.conversations import process_conversation as pc, demand_processing
        from database import conversations, owner_identity_availability
        from config import demand_processing as demand
        from models.conversation import Structured, AppResult

        def apps(uid, conversation, **kw):
            assert kw['is_reprocess']
            calls.append('apps')
            conversation.apps_results = [AppResult(app_id='fixture', content='amber')]

        def observe(name):
            def record(*args, **kwargs):
                if name != 'tasks':
                    assert kwargs['effect_source'].revision == 1
                calls.append(name)
                return True

            return record

        replace(demand, 'enabled', lambda *a: False)
        replace(demand_processing, 'lazy_enrichment_enabled', lambda uid: False)
        replace(conversations, 'db', db)
        if authority:
            authority.install(stack, db)
        else:
            replace(pc, '_get_structured', lambda *a, **kw: (Structured(**notes), False))
            replace(pc, '_enrich_meeting_context', lambda *a: None)
            replace(pc, 'resolve_speakers_for_processing', lambda *a, **kw: False)
        replace(pc, 'trigger_conversation_apps', apps)
        replace(pc, '_save_action_items', observe('tasks'))
        replace(pc, 'extract_memories', observe('memories'))
        replace(pc, 'update_goal_progress', observe('goals'))
        replace(pc.ai_profile_refresh, 'schedule_refresh', observe('profile'))
        replace(pc.ai_profile_refresh, 'refresh_for_finalization', observe('profile'))
        replace(pc, 'submit_with_context', lambda pool, fn, *a, **kw: fn(*a, **kw))
        for name in (
            'record_usage',
            'link_duplicate_captures',
            'dispatch_primary_notes_refresh',
            'emit_finalized_owner_recognition',
        ):
            replace(pc, name, lambda *a, **kw: None)
        replace(owner_identity_availability, 'observe_safely', lambda *a: None)
        replace(conversations, 'invalidate_people_stats_cache', lambda *a: None)
        replace(conversations, '_sync_conversation_search_index', lambda *a: None)
        from database.firestore_write_probe import count_committed_writes

        # Traverse the HTTP age preflight, consumer and wake settlement. Only
        # incoming task identity and the external providers above are fixtures.
        app = FastAPI()
        app.include_router(route.router)
        app.dependency_overrides[route.verify_enrichment_task] = lambda: 0
        replace(route.outbox_firestore, 'ENRICHMENT_OUTBOX', FirestoreEnrichmentOutbox(client=db))
        run_query = db._firestore_api.run_query
        query_reads = []

        def query(*args, **kw):
            stream = list(run_query(*args, **kw))
            query_reads.append(max(1, sum(bool(item.document.name) for item in stream)))
            return iter(stream)

        replace(db._firestore_api, 'run_query', query)
        payload = dict(kind='sync_reprocess', key=task.id, task_token=TOKEN)
        if not eager and not authority:
            # Compare the same two wake-only stops as workerd. The queue
            # handoff is external. Firestore still commits the rotated wake.
            with TestClient(app) as http, patch.object(FirestoreEnrichmentOutbox, '_rearmed') as rearm:
                for reason in ('stale_token', 'not_due'):
                    request = dict(payload)
                    if reason == 'stale_token':
                        request['task_token'] = 'c' * 32
                    else:
                        task.update({'due_at': now.timestamp() + 600})
                    metric = route.enrichment_route._CALLS.labels(
                        'unclaimed' if reason == 'stale_token' else 'session',
                        'stale_wake' if reason == 'stale_token' else 'early_wake',
                    )
                    before = metric._value.get()
                    with measure(db) as cost, count_committed_writes() as committed:
                        result = http.post('/v2/enrichment/run', json=request)
                    assert result.status_code == 200 and result.json()['reason'] == reason, result.text
                    assert metric._value.get() == before + 1
                    assert not calls and not query_reads
                    print(reason, cost['reads'], committed.total, flush=True)
                    assert (cost['reads'], committed.total) == ((2, 0) if reason == 'stale_token' else (8, 1))
                rearm.assert_called_once()
                task.set(wake)
        with TestClient(app) as http, measure(db) as counts, count_committed_writes() as committed:
            response = http.post('/v2/enrichment/run', json=payload)
        assert response.status_code == 200 and response.json()['status'] == 'done', response.text
        assert committed.total >= counts['writes']
        counts['writes'] = committed.total
        counts['reads'] += sum(query_reads)
        print(eager, response.json(), counts, calls, query_reads, flush=True)
        assert calls == ['apps', 'memories', 'tasks', 'goals', 'profile'], calls
        settled = source.get().to_dict()
        assert settled['apps_results'][0]['content'] == 'amber'
        assert settled['structured']['title'] == 'Amber sample'
        assert settled['structured']['overview'] == 'Ship on Tuesday.'
        assert settled['summary_completed_at']
        assert settled['status'] == 'completed'
        if eager:
            from utils.conversations.lazy_enrichment import enrich_settled

            assert settled['go_eager_applied_revision'] == 1
            enrich_settled(OWNER, CID, 'en', eager_revision=1)
            enrich_settled(OWNER, CID, 'en', eager_revision=2)
            assert len(calls) == 5
        else:
            receipt = task.get().to_dict()
            assert receipt['dormant'] and receipt['summary_seen']
        return dict(
            **counts, calls=calls, title=settled['structured']['title'], overview=settled['structured']['overview']
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    result = {}
    for name in ('python', 'effects'):
        db = firestore.Client(project='demo-' + uuid4().hex[:12], credentials=AnonymousCredentials())
        try:
            result[name] = replay(db, name == 'effects')
        finally:
            db.close()
    dest = ROOT / 'internal/adapters/finalizationdocs/testdata/enrichment_batch.json'
    text = json.dumps(result, sort_keys=True, indent=2) + '\n'
    if args.write:
        dest.write_text(text)
    elif dest.read_text() != text:
        raise SystemExit('Batch delivery budget drift')


if __name__ == '__main__':
    main()
