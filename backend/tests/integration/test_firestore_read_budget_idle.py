"""Measure idle finish/projection and pending-work storage reads at two backlog sizes."""

from datetime import datetime, timezone
import os
import time
from urllib.parse import urlsplit
from uuid import uuid4

import fakeredis
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client, sync_jobs
from database.batch_pipeline_projection_finish import PROJECTION_FINISH_ASYNC_CLOCK, PROJECTION_FINISH_DUE_FIELD
from database.batch_pipeline_projection_finish_backfill import BACKFILL_VERSION, backfill_ref
from database.batch_pipeline_projection_followup_clock import DUE_FIELD as FOLLOWUP_DUE_FIELD, MAX_DELAY_SECONDS
from database.batch_pipeline_store import FirestoreStore
from database import processing_attention
from testing.firestore_read_budget import assert_read_budget, delta_reads, snapshot_reads
from utils.batch_pipeline.projection import Projector

pytestmark = pytest.mark.integration
BACKLOG = 200


@pytest.fixture
def client(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('requires a dedicated loopback Firestore emulator')
    assert urlsplit(f'http://{host}').hostname in {'127.0.0.1', 'localhost', '::1'}
    firestore_client = firestore.Client(
        project=f'demo-idle-budget-{uuid4().hex[:8]}', credentials=AnonymousCredentials()
    )
    monkeypatch.setattr(_client, '_firestore_client', firestore_client)
    try:
        yield firestore_client
    finally:
        firestore_client.close()


def _seed(client, collection, backlog, row):
    batch = client.batch()
    for index in range(backlog):
        batch.set(collection.document(f'ineligible-{index:04}'), row)
    batch.commit()


@pytest.mark.parametrize('backlog', [BACKLOG, 2 * BACKLOG])
def test_idle_backlog_projection_sweep(client, monkeypatch, backlog):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PENDING_PAGE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PROJECTION_FINISH_ASYNC_SKIP_ENABLED', 'true')
    store = FirestoreStore('batch_pipeline_test_idle', firestore_client=client)
    backfill_ref(client, store.namespace).set({'complete': True, 'version': BACKFILL_VERSION})
    now = time.time()
    # Ready rows match the finish-state index. Their async clock excludes
    # them from the synchronous finish page, and the follow-up is not due.
    _seed(
        client,
        client.collection(f'{store.namespace}_results'),
        backlog,
        {
            'projection_state': 'ready',
            'committed_at': now - 3600,
            PROJECTION_FINISH_DUE_FIELD: PROJECTION_FINISH_ASYNC_CLOCK,
            FOLLOWUP_DUE_FIELD: now + MAX_DELAY_SECONDS,
        },
    )

    def unexpected_load(*_):
        pytest.fail('idle sweep attempted to load a result')

    projector = Projector(store, unexpected_load, clock=lambda: now)
    before = snapshot_reads()
    counts = projector.sweep()
    delta = delta_reads(before)
    assert counts == {'completed': 0, 'waiting': 0, 'blocked': 0, 'error': 0}
    assert projector.has_async_followups  # A single existence read observes the async backlog.
    print(f'idle_backlog_projection_sweep rows={backlog}: total={delta.reads:g}')
    assert delta.reads > 0, delta
    assert_read_budget('idle_backlog_projection_sweep', delta.reads, delta)


@pytest.mark.parametrize('backlog', [BACKLOG, 2 * BACKLOG])
def test_idle_backlog_pending_work(client, monkeypatch, backlog):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('HOME_STEP_PROJECTION', 'on')
    monkeypatch.setattr(sync_jobs, 'r', fakeredis.FakeRedis())
    uid = 'synthetic-pending-owner'
    collection = client.collection('users').document(uid).collection('conversations')
    # Rows still match the stored processing query, but completed finalization
    # excludes them after the read. This exercises the reader's pagination.
    _seed(
        client,
        collection,
        backlog,
        {
            'status': 'processing',
            'finalization_status': 'completed',
            'created_at': datetime(2026, 1, 1, tzinfo=timezone.utc),
        },
    )
    before = snapshot_reads()
    assert processing_attention.list_items(uid) == []
    assert processing_attention.pending_conversations(uid) == []
    assert sync_jobs.pending_sync_jobs(uid) == []
    delta = delta_reads(before)
    print(f'idle_backlog_pending_work rows={backlog}: total={delta.reads:g}')
    assert delta.reads > 0, delta
    # The 2x case measures the existing growth. The CI ceiling is set on the
    # 200-row run so a regression fails without requiring a custody source fix.
    if backlog == BACKLOG:
        assert_read_budget('idle_backlog_pending_work', delta.reads, delta)
