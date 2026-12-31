"""Review cleanup controls on loopback Firestore."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from config.conversation_purge_switches import REVIEW_HISTORY
from database import conversation_tombstones as tombstones
from database import review_history, review_history_budget as budget, review_store
from tests.integration.test_correction_history_emulator import (  # noqa: F401
    delete_card,
    run_erasures,
    cards,
    history,
    plane,
    route,
)
from tests.integration.test_review_history_jobs import CURSOR, FULL, PARTIAL, history_job, history_present

__all__ = ['cards', 'plane', 'route', 'history']

pytestmark = pytest.mark.integration


def _meter(cards):
    return cards.client.collection('analytics').document('review_history_reads')


@pytest.mark.parametrize('scope', [FULL, PARTIAL])
def test_control_applies_to_saved_pages(cards, route, history, monkeypatch, scope):
    tombstones.accept_deletion(cards.uid, 'gone', owes=scope)
    job = history_job(cards, scope)
    job.update({CURSOR: {'collection': 1}})
    monkeypatch.setenv(REVIEW_HISTORY, 'off')
    assert run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and not _meter(cards).get().exists
    assert history_present(history) == [True, True]


def test_control_applies_to_first_and_repeated_requests(cards, route, history, monkeypatch):
    monkeypatch.setenv(REVIEW_HISTORY, 'false')
    for _ in range(2):
        assert delete_card(route).status_code == 204
        assert not history_job(cards).get().exists and not _meter(cards).get().exists
        assert history_present(history) == [True, True]


def test_daily_handoff(cards, route, history, monkeypatch, caplog):
    job = history_job(cards)
    meter = _meter(cards)
    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = midnight + timedelta(days=1)
    meter.set({'day': midnight, 'reserved': budget.DAILY_SCAN_READS})
    assert delete_card(route).status_code == 204
    assert history_present(history) == [True, True]
    first = job.get().to_dict()
    assert first['due_at'] == first[CURSOR]['resume_at'] == tomorrow
    assert 'daily_limit' in caplog.text
    assert delete_card(route).status_code == 204
    assert job.get().to_dict() == first
    assert meter.get().to_dict()['reserved'] == budget.DAILY_SCAN_READS
    # Move yesterday's reservation and wake into the past, using the emulator's real clock.
    meter.update({'day': midnight - timedelta(days=1)})
    job.update({'due_at': midnight, CURSOR + '.resume_at': midnight})
    assert run_erasures(monkeypatch, route) == ['erased']
    assert meter.get().to_dict() == {'day': midnight, 'reserved': budget.BLOCK}
    assert not job.get().exists and history_present(history) == [False, False]


def test_concurrent_reservations(cards, monkeypatch):
    monkeypatch.setattr(budget, 'DAILY_SCAN_READS', budget.BLOCK)

    def reserve(_):
        try:
            budget.Allowance(cards.client).take(1)
        except budget.Exhausted:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(reserve, range(2))) == [False, True]
    assert _meter(cards).get().to_dict()['reserved'] == budget.BLOCK


def test_owner_lookups_follow_source_claims(cards, route, history, monkeypatch):
    rows = history['kept'][0].parent
    batch = cards.client.batch()
    for i in range(98):
        edit = {'collection': 'conversations', 'document_id': f'other-{i}'}
        batch.set(
            rows.document(f'z{i:03}'), review_store.encode_doc(cards.uid, {'change': {'refs': []}, 'edits': [edit]})
        )
    batch.commit()
    calls = []
    original = review_history._page_owners  # pyright: ignore[reportPrivateUsage]

    def observe(*args):
        calls.append(True)
        return original(*args)

    monkeypatch.setattr(review_history, '_page_owners', observe)
    assert delete_card(route).status_code == 204
    run_erasures(monkeypatch, route)
    assert not calls and not history_job(cards).get().exists
    assert history_present(history) == [False, False] and rows.document('z097').get().exists


@pytest.mark.parametrize('context', [None, {'conversation_id': 'gone'}])
def test_memory_undo_history(cards, route, history, context, caplog):
    ref = history['gone'][0].parent.document('memory')
    row = {
        'phase': 'applied',
        'memory_edit': {'memory_id': 'memory'},
        'before': {'memory_id': 'memory', 'evidence': [{'conversation_id': 'gone'}]},
        'change': {'refs': [], 'context': context},
    }
    ref.set(review_store.encode_doc(cards.uid, row))
    assert delete_card(route).status_code == 204
    assert ref.get().exists and 'undecided=1' in caplog.text
    assert history_job(cards).get().to_dict()[CURSOR]['undecided'] == 1
