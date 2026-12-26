"""Loopback-only proof that kept-source minutes are found and returned once against real Firestore semantics."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import llm_usage, monthly_usage_totals, user_usage
from database.batch_pipeline_projection import ProjectionStore
from database.batch_pipeline_projection_usage import ALLOWANCE_WAIVED, commit_usage
from database.batch_pipeline_store import FirestoreStore
from database.kept_source_minutes import RETURNED_SECONDS, check_charge, find_charges, give_back
from database.legal_holds import DestructiveOperationInProgress
from database.sync_ledger import sync_content_ledger_ref
from utils.batch_pipeline.contracts import ProjectionBinding

pytestmark = pytest.mark.integration
SINCE = datetime(2026, 12, 20, 0, 26, tzinfo=timezone.utc)
CHARGED = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)


@pytest.fixture
def lane(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *_, **__: 'basic')
    monkeypatch.setattr(user_usage, 'resolve_usage_plan_id', lambda *_, **__: 'basic')
    client = firestore.Client(project='demo-kept-source', credentials=AnonymousCredentials())
    uid = 'synthetic-' + uuid4().hex
    user = client.collection('users').document(uid)
    user.set({'synthetic': True})
    store = ProjectionStore(FirestoreStore('batch_pipeline_test_' + uuid4().hex[:12], firestore_client=client))
    binding = ProjectionBinding(uid, 'job', 'content', ('a', 'b'))
    ledger = sync_content_ledger_ref(client, uid, 'content')
    ledger.set({'status': 'processing', 'batch_pipeline': {'segment_ids': ['a', 'b']}})
    user.collection('conversations').document('source').set({'sync_bridge_pending': {'expires_at': 9e9}})
    for sid, seconds in (('a', 60.0), ('b', 120.0)):
        store.ref('results', sid).set(
            {
                'projection_state': 'ready',
                'projection': {
                    'state': 'ready',
                    'speech_seconds': seconds,
                    'persisted_at': (SINCE - timedelta(days=9)).timestamp(),
                    'conversation_id': 'source',
                },
            }
        )
        clock = CHARGED.timestamp() - 60
        hint = {**binding.__dict__, 'segment_ids': ['a', 'b']}
        store.ref('jobs', sid).set({'projection_binding': hint, 'enqueued_at': clock, 'capture_at': clock})
    at = CHARGED.timestamp()
    accounting = store.prepare_accounting(binding, at)

    @firestore.transactional
    def charge(transaction):
        row = ledger.get(transaction=transaction).to_dict()
        commit_usage(
            client, transaction, ledger, row, binding, accounting, 180.0, at, monthly_usage_totals.queue_increment
        )

    charge(client.transaction())
    ledger.update({'status': 'completed'})
    # Ordinary speech of the same hour, which has to stay.
    user_usage.update_hourly_usage(
        uid, CHARGED, {'transcription_seconds': 300, 'speech_seconds': 300}, firestore_client=client
    )
    return client, uid, user, ledger, store


def used(user):
    hour = user.collection('hourly_usage').document('2026-12-21-09').get().to_dict()
    month = user.collection('monthly_usage_totals').document('2026-12').get().to_dict()
    counts = [hour, hour['plan_usage']['basic'], month['totals'], month['days']['21']]
    values = {row[name] for row in counts for name in ('transcription_seconds', 'speech_seconds')}
    assert len(values) == 1
    return values.pop()


def test_two_workers_return_the_same_minutes_once(lane):
    client, uid, user, ledger, store = lane
    assert used(user) == 480
    found, skipped = find_charges(store, uid, SINCE)
    assert len(found) == 1, (skipped, ledger.get().to_dict())
    [charge] = found
    assert (charge.hours, dict(skipped)) == ({'2026-12-21-09': 180}, {})
    assert check_charge(client, uid, charge) and used(user) == 480
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: give_back(client, uid, charge), range(2)))
    assert sorted(results) == [False, True]
    assert used(user) == 300
    row = ledger.get().to_dict()
    assert row[RETURNED_SECONDS] == row['allowance_billed_seconds'] == 180 and row[ALLOWANCE_WAIVED] is True
    assert find_charges(store, uid, SINCE)[0] == []


def test_an_account_being_erased_gets_no_write(lane):
    client, uid, user, ledger, store = lane
    [charge], _ = find_charges(store, uid, SINCE)
    client.collection('account_deletions').document(uid).set({'wipe_status': 'pending'})
    with pytest.raises(DestructiveOperationInProgress):
        give_back(client, uid, charge)
    assert used(user) == 480 and RETURNED_SECONDS not in ledger.get().to_dict()
