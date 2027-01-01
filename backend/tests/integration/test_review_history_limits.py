"""Review cleanup controls on loopback Firestore."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from google.api_core.exceptions import Aborted

from config.conversation_purge_switches import REVIEW_HISTORY
from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database import review_history, review_history_budget as budget, review_store
from tests.integration.test_correction_history_emulator import (  # noqa: F401
    conversation_rows,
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


def _meters(cards):
    return [cards.client.collection('analytics').document(f'review_history_reads_s{i}') for i in range(budget.SHARDS)]


def _seed(cards, day, reserved):
    batch = cards.client.batch()
    for meter in _meters(cards):
        batch.set(meter, {'day': day, 'reserved': reserved})
    batch.commit()


def _spent(cards, day):
    rows = [doc.to_dict() or {} for doc in cards.client.get_all(_meters(cards))]
    assert all(0 <= row.get('reserved', 0) <= budget.DAILY_SCAN_READS // budget.SHARDS for row in rows)
    return sum(row['reserved'] for row in rows if row.get('day') == day)


@pytest.mark.parametrize('scope', [FULL, PARTIAL])
def test_control_applies_to_saved_pages(cards, route, history, monkeypatch, scope):
    tombstones.accept_deletion(cards.uid, 'gone', owes=scope)
    job = history_job(cards, scope)
    job.update({CURSOR: {'collection': 1}})
    monkeypatch.setenv(REVIEW_HISTORY, 'off')
    assert run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and not any(doc.exists for doc in cards.client.get_all(_meters(cards)))
    assert history_present(history) == [True, True]


def test_control_applies_to_first_and_repeated_requests(cards, route, history, monkeypatch):
    monkeypatch.setenv(REVIEW_HISTORY, 'false')
    for _ in range(2):
        assert delete_card(route).status_code == 204
        assert not history_job(cards).get().exists and not any(
            doc.exists for doc in cards.client.get_all(_meters(cards))
        )
        assert history_present(history) == [True, True]


def test_daily_handoff(cards, route, history, monkeypatch, caplog):
    job = history_job(cards)
    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = midnight + timedelta(days=1)
    _seed(cards, midnight, budget.DAILY_SCAN_READS // budget.SHARDS)
    assert delete_card(route).status_code == 204
    assert history_present(history) == [True, True]
    first = job.get().to_dict()
    assert first['due_at'] == first[CURSOR]['resume_at'] == tomorrow
    assert 'daily_limit' in caplog.text
    assert delete_card(route).status_code == 204
    assert job.get().to_dict() == first
    assert _spent(cards, midnight) == budget.DAILY_SCAN_READS
    # Move yesterday's reservation and wake into the past, using the emulator's real clock.
    _seed(cards, midnight - timedelta(days=1), budget.DAILY_SCAN_READS // budget.SHARDS)
    job.update({'due_at': midnight, CURSOR + '.resume_at': midnight})
    assert run_erasures(monkeypatch, route) == ['erased']
    assert _spent(cards, midnight) == budget.BLOCK
    assert not job.get().exists and history_present(history) == [False, False]


@pytest.mark.parametrize('voice_first', [True, False])
def test_voice_work_precedes_daily_resume(cards, voice_first):
    uid = cards.uid
    tombstones.accept_deletion(uid, 'gone', owes=FULL, voice_samples_too=True, expected_exists=True)
    job = history_job(cards)
    tomorrow = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    cursor = {'collection': 1, 'resume_at': tomorrow}

    def save_voice():
        tombstones.save_voice_pending(cards.client, uid, 'gone', ['donor'], [])

    if voice_first:
        save_voice()
    tombstones.save_history_cursor(uid, 'gone', FULL, cursor, observed=job.get().to_dict())
    if not voice_first:
        assert job.get().to_dict()['due_at'] == tomorrow
        save_voice()
    row = job.get().to_dict()
    assert row['due_at'] <= datetime.now(timezone.utc) + timedelta(seconds=jobs.INTERRUPTED_DELETE_SECONDS)
    assert row[CURSOR] == cursor
    assert (tombstones.deletion_of(cards.client, uid, 'gone') or {})['voice_pending'] == ['donor']


def test_contended_shards_retry_without_parking(cards, route, history, monkeypatch):
    attempts = []

    def busy(transaction, ref, needed):
        attempts.append(ref.id)
        raise Aborted('contention')

    with monkeypatch.context() as fault:
        fault.setattr(budget, '_reserve', busy)
        assert delete_card(route).status_code == 204
    assert len(attempts) == len(set(attempts)) == 2
    job = history_job(cards)
    assert 'resume_at' not in job.get().to_dict()[CURSOR]
    assert history_present(history) == [True, True]
    assert run_erasures(monkeypatch, route) == ['erased']
    assert not job.get().exists and history_present(history) == [False, False]


def test_concurrent_reservations(cards, monkeypatch):
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    cap = budget.DAILY_SCAN_READS
    # Leave exactly one block available per shard and race for the remaining grants.
    _seed(cards, today, cap // budget.SHARDS - budget.BLOCK)
    before = _spent(cards, today)

    def reserve(_):
        try:
            budget.Allowance(cards.client).take(budget.BLOCK)
        except (budget.Exhausted, budget.ReservationBusy):
            return False
        return True

    with ThreadPoolExecutor(max_workers=24) as workers:
        granted = sum(workers.map(reserve, range(96)))
    assert granted > 0
    assert _spent(cards, today) == before + granted * budget.BLOCK <= cap
    # A lock conflict can leave a shard unused. Spend those remaining blocks serially.
    for shard in range(budget.SHARDS):
        monkeypatch.setattr(budget, 'sample', lambda population, count: [shard, (shard + 1) % budget.SHARDS])
        granted += reserve(None)
    assert granted == budget.SHARDS and _spent(cards, today) == cap
    with pytest.raises(budget.Exhausted):
        budget.Allowance(cards.client).take(1)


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
    assert not history_job(cards).get().exists and history_present(history) == [False, False]


def test_unrelated_memory_does_not_rearm_worker(cards, route, history, monkeypatch, caplog):
    ref = history['kept'][0].parent.document('unrelated')
    ref.set(review_store.encode_doc(cards.uid, {'memory_edit': {'memory_id': 'other'}, 'change': {'refs': []}}))
    monkeypatch.setattr(review_history, 'REQUEST_PAGES', 0)
    assert delete_card(route).status_code == 204
    assert history_job(cards).get().exists
    assert run_erasures(monkeypatch, route) == ['erased']
    assert ref.get().exists and 'undecided=1' in caplog.text
    assert not history_job(cards).get().exists and history_present(history) == [False, False]


@pytest.mark.parametrize('missing', [True, False])
def test_mark_persists_across_switch_change(cards, route, history, monkeypatch, missing):
    if missing:
        conversation_rows(cards).document('gone').delete()
        monkeypatch.setattr(route.routes, 'has_voice_samples_taught_from', lambda *args: False)
    with monkeypatch.context() as disabled:
        disabled.setenv(REVIEW_HISTORY, 'off')
        assert delete_card(route).status_code == 204
    mark = tombstones.deletion_of(cards.client, cards.uid, 'gone')
    assert mark and mark['review_history_excluded'] is missing
    assert history_present(history) == [True, True]
    assert delete_card(route).status_code == 204
    run_erasures(monkeypatch, route)
    assert history_present(history) == [missing, missing] and not history_job(cards).get().exists
