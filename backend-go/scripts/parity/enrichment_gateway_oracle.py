"""Measure a complete notes gateway turn and its usage writes. Local emulator only."""

import argparse
from collections import Counter
from contextlib import contextmanager
import json
import os
from unittest.mock import patch
from uuid import uuid4

from enrichment_receipt_oracle import (
    ROOT,
    AnonymousCredentials,
    firestore,
    measure as receipt,
    outbox,
    Claim,
    OutboxKind,
    FirestoreEnrichmentOutbox,
    key,
)
from database.conversation_finalization_jobs import _job_id
from database import _client, batch_pipeline_privacy as privacy, llm_gateway_accounting, llm_usage
from fastapi.testclient import TestClient
from llm_gateway.gateway import idempotency, idempotency_store
from llm_gateway.gateway.accounting import build_accounting_event
from llm_gateway.gateway.executor import ProviderRegistry
from llm_gateway.gateway.providers import FakeChatCompletionProvider, fake_success_response
from llm_gateway.gateway.schemas import ProviderRef
from llm_gateway.main import app
from llm_gateway.routers import dependencies, openai_compatible
from utils.llm.finalization_notes_operation import notes_v2_operation_id
from utils.llm.idempotency_request import NOTES_DAILY_USAGE_GATEWAY, NOTES_DAILY_USAGE_HEADER, NOTES_V2_ROUTE

OWNER = 'fixture-owner'
OUT = ROOT / 'internal/adapters/syncfinalization'
TOKEN = 'synthetic-gateway-token'
MODEL = 'omi:auto:conv-structure'


@contextmanager
def measure(db):
    counts = Counter()
    api = db._firestore_api
    get, commit = api.batch_get_documents, api.commit

    def reads(request, *args, **kwargs):
        counts['reads'] += len(request['documents'])
        return get(request, *args, **kwargs)

    def writes(request, *args, **kwargs):
        result = commit(request, *args, **kwargs)
        counts['writes'] += len(request['writes'])
        return result

    with patch.object(api, 'batch_get_documents', reads), patch.object(api, 'commit', writes):
        yield counts


def post(db, v2):
    # Only the model is simulated. Use the same gateway app, operation store,
    # deletion fences, usage ledger and user-day rollup as a managed notes turn.
    uid = OWNER
    user = db.collection('users').document(uid)
    user.set({'subscription': {'plan': 'pro'}})
    notes = json.loads((OUT / 'testdata/enrichment_source.json').read_text())['cases']['basic']
    body = dict(
        model=MODEL,
        messages=[
            {'role': 'system', 'content': (OUT / 'enrichment_system.txt').read_text()},
            {'role': 'user', 'content': notes['user']},
        ],
        metadata={'omi_feature': 'conv_structure'},
        stream=False,
    )
    answer = json.dumps(
        dict(
            title='Amber sample',
            overview='Ship on Tuesday.',
            sections=[],
            action_items=[dict(description='Ship sample', source_segment_ids=['s0', 'fake'])],
        ),
        separators=(',', ':'),
    )
    response = fake_success_response(ProviderRef(provider='openai', model='fixture-notes'), content=answer)
    response['usage'] = {'prompt_tokens': 20, 'completion_tokens': 5, 'total_tokens': 25}
    provider = FakeChatCompletionProvider([response])
    headers = {
        'Authorization': 'Bearer ' + TOKEN,
        'X-Omi-Service-Caller': 'backend',
        'X-Omi-User-Uid': uid,
        'X-Omi-LLM-Feature': 'conv_structure',
    }
    key = notes_v2_operation_id(_job_id(uid, 'fixture-sync', 1), 1)
    if v2:
        headers.update(
            {'Idempotency-Key': key, 'X-Omi-Request-Id': key, NOTES_DAILY_USAGE_HEADER: NOTES_DAILY_USAGE_GATEWAY}
        )
    pending = []
    env = {
        idempotency_store.DATA_PLANE_ENV: db.project,
        idempotency.ENVIRONMENT_SETTING: 'prod',
        'OMI_LLM_GATEWAY_SERVICE_TOKEN': TOKEN,
        'LLM_GATEWAY_IDEMPOTENCY_ENABLED': 'true',
    }
    with (
        patch.dict(os.environ, env),
        patch.object(_client, 'get_pinned_data_plane_firestore_client', {db.project: db}.__getitem__),
        patch.dict(
            app.dependency_overrides,
            {
                dependencies.get_provider_registry: lambda: ProviderRegistry(
                    {'openai': provider, 'openrouter': FakeChatCompletionProvider()}
                )
            },
        ),
        patch.object(openai_compatible, 'schedule_attempt_trace', lambda ctx, trace: pending.append((ctx, trace))),
        TestClient(app) as client,
    ):
        with measure(db) as totals:
            result = client.post(NOTES_V2_ROUTE if v2 else '/v1/chat/completions', json=body, headers=headers)
            assert result.status_code == 200, result.text
            assert result.json()['choices'][0]['message']['content'] == answer
            # Drain deferred accounting deterministically against the same emulator.
            for context, trace in pending:
                for attempt in trace.attempts:
                    event = build_accounting_event(context, attempt)
                    assert llm_gateway_accounting.record_llm_gateway_attempt(
                        event.as_dict(), firestore_client=db, fence_account_deletion=True
                    )
            if result.headers.get(NOTES_DAILY_USAGE_HEADER) != NOTES_DAILY_USAGE_GATEWAY:
                llm_usage.record_llm_usage(uid, 'conv_structure', MODEL, 20, 5, firestore_client=db)
        if v2:
            with measure(db) as recovery:
                lookup = client.get(NOTES_V2_ROUTE + '/' + key, headers=headers)
                assert lookup.status_code == 200 and lookup.content == result.content
        assert len(provider.calls) == 1
    [daily] = list(user.collection('llm_usage').stream())
    assert daily.get('conv_structure') == {MODEL: {'call_count': 1, 'input_tokens': 20, 'output_tokens': 5}}
    assert len(list(db.collection('llm_gateway_attempts').stream())) == 1
    return dict(
        operation=key if v2 else None,
        reads=totals['reads'],
        writes=totals['writes'],
        lookup_reads=recovery['reads'] if v2 else 0,
    )


def delivery(db):
    baseline = receipt(db)
    before = baseline['before']
    now = baseline['now']
    owner, cid = before['uid'], before['conversation_id']
    row_id = before['document_id']
    ref = db.collection(outbox.COLLECTION).document(row_id)
    ref.set({**before, 'version': 8})
    claim = Claim(OutboxKind.ENRICHMENT, row_id, 'lease', 'a' * 32, 1, now + 30, owner, {'version': 7}, None)
    wakes = []
    store = FirestoreEnrichmentOutbox(client=db, create_wake=lambda *args: wakes.append(args))
    with patch.object(outbox, 'settle_seconds', return_value=600), measure(db) as rearm:
        assert store.record_summary(claim) and store.ack(claim, 'processed', now=now)
    pending = ref.get().to_dict()
    assert wakes == [(row_id, pending['task_token'], now + 600)]
    assert pending.pop('task_token') != before['task_token']
    effects = db.collection(outbox.COLLECTION).document(key(owner, cid + '\0effects'))
    effects.set(
        {
            'uid': owner,
            'conversation_id': cid,
            'effects_only': True,
            'owner': 'existing',
            'lease_until': now + 10,
            'version': 4,
        }
    )
    handler = 'https://fixture.run.app/v2/enrichment/run'
    binding = dict(queue='fixture', handler=handler, audience=handler, invoker_sa='fixture@example.test')
    lane = outbox.summary_delivery.LANE_CONTEXT.set('batch')
    try:
        with (
            patch.object(outbox, 'get_firestore_client', return_value=db),
            patch.object(outbox, '_effects_binding', return_value=binding),
            patch.object(outbox, '_enqueue') as enqueue,
            patch.object(outbox, 'time', **{'time.return_value': now}),
            measure(db) as debt,
        ):
            outbox.mark_effects(owner, cid, 'en')
            enqueue.assert_called_once()
    finally:
        outbox.summary_delivery.LANE_CONTEXT.reset(lane)
    marked = effects.get().to_dict()
    assert marked.pop('task_token') == enqueue.call_args.args[0]['task_token']
    assert debt['reads'] == 0 and debt['writes'] == 1
    return dict(rearm=dict(after=pending, **rearm), effects=dict(after=marked, reads=0, writes=1))


def privacy_walk(db, case):
    uid, cid = OWNER, 'fixture-conversation'
    user = db.collection('users').document(uid)
    if case != 'missing_user':
        fields = {'data_protection_level': 'e2ee' if case == 'e2ee' else 'enhanced'}
        if case == 'migrating':
            fields['migration_status'] = {}
        user.set(fields)
    user.collection('conversations').document(cid).set({'status': 'completed'})
    if case == 'tombstone':
        user.collection('deleted_conversations').document(cid).set({'deleted': True})
    if case == 'deleted':
        db.collection('account_deletions').document(uid).set({'wipe_status': 'running'})
    if case in ('generation', 'purging'):
        db.collection(privacy.PRIVACY_COLLECTION).document(privacy.privacy_owner_key(uid)).set(
            {'generation': 4 if case == 'generation' else 0, 'purging': case == 'purging', 'blocked': False}
        )

    @firestore.transactional
    def check(tx):
        return privacy._assert_batch_write_allowed_live(db, tx, uid, conversation_ids=[cid], expected_generation=0)

    with patch.object(privacy, 'lever_enabled', return_value=False), measure(db) as counts:
        try:
            assert check(db.transaction()) == 0
            allowed = True
        except privacy.BatchPrivacyBlocked:
            allowed = False
    assert allowed == (case == 'live')
    return dict(allowed=allowed, reads=counts['reads'], writes=counts['writes'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    result = {}
    for name in ['python', 'v2']:
        db = firestore.Client(project='demo-' + uuid4().hex[:12], credentials=AnonymousCredentials())
        try:
            result[name] = post(db, name == 'v2')
            if name == 'python':
                result.update(delivery(db))
        finally:
            db.close()
    print(
        'Python and v2 gateway + usage, first summary supersession and deferred effects:',
        {k: (v['reads'], v['writes']) for k, v in result.items()},
    )
    result['privacy'] = {}
    for case in ('live', 'deleted', 'tombstone', 'missing_user', 'e2ee', 'migrating', 'generation', 'purging'):
        db = firestore.Client(project='demo-' + uuid4().hex[:12], credentials=AnonymousCredentials())
        try:
            result['privacy'][case] = privacy_walk(db, case)
        finally:
            db.close()
    print('Python live privacy walk:', result['privacy']['live'])
    dest = ROOT / 'internal/adapters/finalizationdocs/testdata/enrichment_gateway.json'
    text = json.dumps(result, sort_keys=True, indent=2) + '\n'
    if args.write:
        dest.write_text(text)
    elif dest.read_text() != text:
        raise SystemExit('Gateway budget drift')


if __name__ == '__main__':
    main()
