"""Late-sweep execution paging over real Firestore cursors; isolated loopback emulator only."""

from datetime import datetime, timedelta, timezone
import os

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import batch_privacy_late_sweeps as late_sweeps

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')),
    reason='isolated loopback Firestore emulator required',
)

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
TIE = NOW - timedelta(hours=1)
REASONS = frozenset({'account_deleted'})


@pytest.fixture
def client(monkeypatch):
    client = firestore.Client(project='demo-late-sweep-paging', credentials=AnonymousCredentials())
    for snapshot in client.collection(late_sweeps.COLLECTION).stream():
        snapshot.reference.delete()
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_late_erasure_execute":100}')
    monkeypatch.setattr(late_sweeps, 'RESTRICTED_EXECUTE_SCAN', 5)
    yield client
    for snapshot in client.collection(late_sweeps.COLLECTION).stream():
        snapshot.reference.delete()


def _seed(client, rows):
    for doc_id, reason, execute_at in rows:
        client.collection(late_sweeps.COLLECTION).document(doc_id).set(
            {'uid': f'synthetic-{doc_id}', 'reason': reason, 'execute_at': execute_at}
        )


def _admitted(client, cap=1):
    return [event.id for event in late_sweeps._execution_candidates(client, NOW, cap, REASONS)]


def test_rows_sharing_execute_at_across_page_boundaries_are_all_reached(client):
    # One tie group of 12 straddles both page boundaries (pages of 5): 8 skipped rows first,
    # then 4 admitted ones, one of them as the last row of a full page.
    tied = [(f't{i:02d}', 'recording_policy' if i < 8 else 'account_deleted', TIE) for i in range(12)]
    later = [('u00', 'account_deleted', TIE + timedelta(minutes=1))]
    _seed(client, tied + later)

    assert _admitted(client) == ['t08', 't09', 't10', 't11', 'u00']


def test_short_raw_page_ends_paging_and_full_skipped_pages_continue(client, monkeypatch):
    pages = []
    real = late_sweeps.due_jobs

    def counted(**kwargs):
        page = real(**kwargs)
        pages.append(len(page))
        return page

    monkeypatch.setattr(late_sweeps, 'due_jobs', counted)
    _seed(client, [(f's{i:02d}', 'recording_policy', TIE) for i in range(10)] + [('s10', 'account_deleted', TIE)])

    assert _admitted(client) == ['s10']
    # Two full pages of skipped rows, then a short raw page with the admitted row ends paging.
    assert pages == [5, 5, 1]


def test_page_cap_bounds_reads_even_when_admitted_rows_wait_behind(client, monkeypatch):
    pages = []
    real = late_sweeps.due_jobs

    def counted(**kwargs):
        page = real(**kwargs)
        pages.append(len(page))
        return page

    monkeypatch.setattr(late_sweeps, 'due_jobs', counted)
    skipped = [(f'r{i:02d}', 'recording_policy', TIE) for i in range(5 * late_sweeps.RESTRICTED_EXECUTE_PAGES)]
    _seed(client, skipped + [('z00', 'account_deleted', TIE)])

    assert _admitted(client) == []
    assert pages == [5] * late_sweeps.RESTRICTED_EXECUTE_PAGES
