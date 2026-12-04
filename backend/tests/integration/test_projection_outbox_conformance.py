"""Projection catch-up with the Firestore, PostgreSQL and simulator stores."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import batch_pipeline_projection_outbox as outbox
from testing.store_fixtures import store_backend  # noqa: F401
from utils.batch_pipeline.projection_outbox import ProjectionOutbox

pytestmark = pytest.mark.integration


def test_pl939_lost_wake_recovers_behind_old_projection_debt(store_backend, monkeypatch):
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'true')
    store = store_backend.store
    owner = store_backend.uid('o')
    store_backend.seed_user('o')
    now = 1000.0

    def commit_due(segment, due_at):
        def commit(tx):
            tx.put('jobs', segment, {'segment_id': segment, 'owner_id': owner, 'state': 'committed'})
            tx.put(
                'results',
                segment,
                {
                    'segment_id': segment,
                    'projection_state': 'pending',
                    'log_sequence': 1,
                    outbox.KIND_FIELD: outbox.KIND,
                    outbox.DUE_FIELD: due_at,
                },
            )

        store.run(commit)
        return outbox.DueObligation(outbox.Obligation(segment, 1), due_at)

    oldest = commit_due('oldest', 100.0)
    commit_due('older', 110.0)
    query = Mock(wraps=store.projection_outbox_page)
    monkeypatch.setattr(store, 'projection_outbox_page', query)
    projector_store = SimpleNamespace(store=store)
    coordinator = ProjectionOutbox(store, SimpleNamespace(store=projector_store), clock=lambda: now)

    def scan_one_page():
        reads_before = query.call_count
        page = coordinator.scan(1)
        assert query.call_count == reads_before + 1
        assert query.call_args.args == (now, 1)
        return page

    for _ in range(3):
        assert scan_one_page() == [oldest]
        now += 5.0

    # The write survives a lost wake. The old page stays full, and a
    # future obligation sits immediately beyond the recent turn's cutoff.
    recent = commit_due('recent', now)
    commit_due('future', now + 60.0)
    assert scan_one_page() == [recent]
    observer = ProjectionOutbox(store, SimpleNamespace(store=projector_store), clock=lambda: now)
    assert not observer.has_coverage()

    now += 5.0
    assert scan_one_page() == [oldest]
