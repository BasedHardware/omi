"""The outbox row of a notes rebuild that Go's late words ask for: its rules, switch and daily limit (SCA-10978).

``test_go_late_notes.py`` covers what such a rebuild leaves alone. The rows hold synthetic text.
"""

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import Aborted, PermissionDenied

from config import refactor_modes
from database import action_item_refresh, late_notes_budget
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_enrichment_route import KEY, SUMMARY, _deliver, rows  # noqa: F401
from tests.unit.test_sync_reprocess_coalesce import state  # noqa: F401
from utils.conversations.summary_delivery import late_rebuild
from utils.enrichment import age_gate, late_words
from utils.enrichment import outbox as reprocess

NEW, KEEP = {'tasks': 'new', 'quiet': False}, {'tasks': 'keep', 'quiet': False}
QUIET = {'tasks': 'new', 'quiet': True}


# ------------------------------------------------------------------ the outbox row


@pytest.fixture
def asked(rows, monkeypatch):  # noqa: F811
    """A finished row that Go's late words opened again, and a recorder for what each run was told."""
    row, told = rows[0][KEY], []
    row.update(summary_seen=True, go_late={**NEW, 'version': row['version']})
    keeps = MagicMock(return_value=False)
    monkeypatch.setattr(action_item_refresh, 'keeps_tasks', keeps)

    def process(uid, conversation_id, language):
        told.append((late_rebuild(conversation_id), late_rebuild('another')))
        return SUMMARY

    return SimpleNamespace(rows=rows, row=lambda: rows[0][KEY], told=told, process=process, keeps=keeps)


@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('late', [KEEP, QUIET, None])
def test_the_rules_hold_for_the_whole_run_and_no_longer(asked, legacy, late):
    asked.row()['go_late'] = late and {**late, 'version': asked.row()['version']}
    if legacy:
        assert reprocess.run(KEY, asked.row()['task_token'], asked.process, now=10_000.0) == 'processed'
    else:
        assert _deliver(asked.rows, asked.process).outcome == 'done'
    want = {'conversation_id': 'c', 'keep_tasks': False, 'quiet': late == QUIET} if late else {}
    assert asked.told == [(want, {})]
    assert late_rebuild('c') == {}
    if late:
        assert asked.keeps.call_args.kwargs == {'earlier_notes_made_any': late == KEEP, 'effects_only': False}


@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('switch, runs', [(None, 1), ('true', 1), ('false', 0)])
def test_the_switch_settles_the_request_without_a_model_call(asked, monkeypatch, switch, runs, legacy):
    if switch is None:
        monkeypatch.delenv('GO_LATE_NOTES_REBUILD_ENABLED', raising=False)
    else:
        monkeypatch.setenv('GO_LATE_NOTES_REBUILD_ENABLED', switch)
    if legacy:
        status = reprocess.run(KEY, asked.row()['task_token'], asked.process, now=10_000.0)
        assert status == ('processed' if runs else 'late_words_off')
    else:
        result = _deliver(asked.rows, asked.process)
        assert (result.outcome, result.reason) == (('done', 'processed') if runs else ('discarded', 'late_words_off'))
    assert len(asked.told) == runs
    assert asked.row()['dormant'] and asked.row()['summary_seen'] and asked.row()['due_at'] is None
    # On again: the settled request stays settled.
    monkeypatch.setenv('GO_LATE_NOTES_REBUILD_ENABLED', 'true')
    assert _deliver(asked.rows, asked.process, now=20_000.0).outcome == 'stale'
    assert len(asked.told) == runs


def test_the_switch_drops_only_late_words(asked, monkeypatch):
    monkeypatch.setenv('GO_LATE_NOTES_REBUILD_ENABLED', 'false')
    # Python sync joined the open request: it runs, and still leaves the tasks of the earlier notes alone.
    asked.row()['go_late'].update(KEEP)
    reprocess.mark('u', 'c', 'en', now=0)
    assert _deliver(asked.rows, asked.process).outcome == 'done'
    assert len(asked.told) == 1 and asked.told[0][0]
    # Python's next request on the finished row is its own.
    reprocess.mark('u', 'c', 'en', now=20_000)
    assert asked.row()['go_late'] is None
    assert _deliver(asked.rows, asked.process, now=30_000.0).outcome == 'done'
    assert asked.told[1] == ({}, {})


def test_lazy_effects_follow_the_same_rules(asked, monkeypatch):
    written = MagicMock()
    monkeypatch.setattr(reprocess, 'get_firestore_client', lambda: written)
    with late_words.applied({**asked.row(), 'uid': 'u', 'conversation_id': 'c'}):
        reprocess.mark_effects('u', 'c', 'en')
    reprocess.mark_effects('u', 'c', 'en')
    late, own = [call.args[0]['go_late'] for call in written.collection().document().set.call_args_list]
    assert late == {**NEW, 'version': None} and own is None


# ------------------------------------------------------------------ the shared daily limit

DAY = 86400.0
FAILED = 'failed'


@pytest.fixture
def capped(asked, monkeypatch):
    """A request to rebuild notes that were finished once, and the counter that all services share."""
    asked.row()['go_late'].update(KEEP, extra=True)
    store = StrictFirestore({})
    monkeypatch.setattr(reprocess, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(late_notes_budget.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(late_notes_budget, 'run_transactional', lambda client, fn: fn(client.transaction()))
    monkeypatch.setattr(refactor_modes, 'GO_LATE_NOTES_DAILY_LIMIT', 1)

    def taken(day=0):
        date = datetime.fromtimestamp(day * DAY, timezone.utc).strftime('%Y-%m-%d')
        return (late_notes_budget.COLLECTION, date)

    def deliver(*, legacy=False, now=10_000.0, process=asked.process):
        if legacy:
            return reprocess.run(KEY, asked.row()['task_token'], process, now=now)
        return _deliver(asked.rows, process, now=now).outcome

    asked.store, asked.taken, asked.deliver = store, taken, deliver
    asked.count = lambda day=0: (store.rows.get(taken(day)) or {}).get('count', 0)
    return asked


def skipped(reason):
    return late_words.SKIPPED.labels(reason=reason)._value.get()


@pytest.mark.parametrize('legacy', [False, True])
def test_a_run_past_the_limit_waits_for_the_next_day(capped, legacy):
    capped.store.rows[capped.taken()] = {'count': 1}
    before, counted = deepcopy(capped.row()), skipped('limit')
    assert capped.deliver(legacy=legacy) == 'deferred'
    row = capped.row()
    assert capped.told == [] and capped.count() == 1 and skipped('limit') == counted + 1
    # No attempt, lease, settlement, new version or failure: only the wake moved.
    changed = {name for name in row if row[name] != before.get(name) and not name.startswith('first_summary_policy')}
    assert changed == {'due_at', 'task_due_at', 'task_token', 'first_pending_at', 'go_late'}
    assert DAY <= row['due_at'] == row['task_due_at'] <= DAY + late_words.WAIT_SPREAD_SECONDS
    assert capped.rows[1][-1]['task_token'] == row['task_token']  # Its wake is on the queue.
    assert row['go_late'] == {**before['go_late'], 'waiting': True, 'quiet': True}
    # An early wake changes nothing. The next day's runs it once and announces nothing.
    assert _deliver(capped.rows, capped.process, now=20_000.0).outcome == 'deferred'
    assert capped.deliver(legacy=legacy, now=capped.row()['due_at']) == ('processed' if legacy else 'done')
    assert [told[0]['quiet'] for told in capped.told] == [True]
    assert capped.row()['go_late']['waiting'] is False  # Go may ask again.
    assert capped.count() == 1 and capped.count(1) == 1


def test_waiting_runs_are_spread_over_the_next_morning(capped):
    capped.store.rows[capped.taken()] = {'count': 1}
    due = {late_words.admit(capped.row(), capped.store, None, now=10_000.0)[0]['due_at'] for _ in range(20)}
    assert len(due) == 20 and max(due) - min(due) > 1800


@pytest.mark.parametrize('stored', [{}, {'count': 'x'}, {'count': -1}, {'count': True}, FAILED])
def test_an_unreadable_counter_stops_extra_runs(capped, monkeypatch, stored):
    if stored == FAILED:
        monkeypatch.setattr(late_notes_budget, 'run_transactional', MagicMock(side_effect=PermissionDenied('no')))
    else:
        capped.store.rows[capped.taken()] = stored
    counted = skipped('unreadable')
    assert capped.deliver() == 'deferred'
    assert capped.told == [] and skipped('unreadable') == counted + 1
    assert capped.row()['due_at'] >= DAY and not capped.row().get('claim_attempts')


def test_contention_on_the_counter_retries_the_task_and_never_waits_a_day(capped, monkeypatch):
    monkeypatch.setattr(late_notes_budget, 'run_transactional', MagicMock(side_effect=Aborted('busy')))
    before, counted = deepcopy(capped.row()), skipped('unreadable')
    with pytest.raises(Aborted):
        capped.deliver(legacy=True)
    assert capped.row() == before and capped.told == [] and skipped('unreadable') == counted


def test_a_limit_of_zero_allows_no_extra_run(capped, monkeypatch):
    monkeypatch.setattr(refactor_modes, 'GO_LATE_NOTES_DAILY_LIMIT', 0)
    assert capped.deliver() == 'deferred'
    assert capped.told == [] and capped.count() == 0


@pytest.mark.parametrize('legacy', [False, True])
def test_every_paid_retry_takes_a_run(capped, monkeypatch, legacy):
    monkeypatch.setattr(refactor_modes, 'GO_LATE_NOTES_DAILY_LIMIT', 2)
    fails = MagicMock(side_effect=Aborted('retry'))
    for attempt in range(2):
        if legacy:
            with pytest.raises(Aborted):
                capped.deliver(legacy=True, process=fails, now=10_000.0 + attempt * 5000)
        else:
            assert capped.deliver(process=fails, now=10_000.0 + attempt * 5000) == 'retry'
    assert capped.count() == 2
    attempts = capped.row().get('claim_attempts')
    assert capped.deliver(legacy=legacy, now=25_000.0) == 'deferred'
    assert fails.call_count == 2 and capped.row().get('claim_attempts') == attempts


@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('kind', ['first', 'python', 'joined', 'repair'])
def test_other_runs_pass_at_the_limit_and_take_none(capped, legacy, kind):
    capped.store.rows[capped.taken()] = {'count': 1}
    row = capped.row()
    if kind == 'first':
        row['go_late']['extra'] = False  # A clip that only had a title gets its first notes.
    elif kind == 'python':
        row['go_late'] = None
    elif kind == 'joined':
        reprocess.mark('u', 'c', 'en', now=0)
    else:
        row['summary_repair'] = True
    assert capped.deliver(legacy=legacy) == ('processed' if legacy else 'done')
    assert len(capped.told) == 1 and capped.count() == 1


def test_python_sync_does_not_inherit_the_wait(capped):
    capped.store.rows[capped.taken()] = {'count': 1}
    assert capped.deliver() == 'deferred'
    # A capture bridge only hurries a request, so it does not get around the limit.
    assert reprocess.expedite_update(11_000.0)(capped.row()) == (capped.row(), None)
    reprocess.mark('u', 'c', 'en', now=12_000)
    row = capped.row()
    assert row['due_at'] == 12_000 + reprocess.settle_seconds() == row['task_due_at']
    assert row['first_pending_at'] == 12_000 and capped.rows[1][-1]['task_token'] == row['task_token']
    assert capped.deliver(now=row['due_at']) == 'done'
    assert len(capped.told) == 1 and capped.count() == 1


def test_the_switch_settles_a_request_before_it_takes_a_run(capped, monkeypatch):
    monkeypatch.setenv('GO_LATE_NOTES_REBUILD_ENABLED', 'false')
    assert capped.deliver() == 'discarded'
    assert capped.count() == 0 and capped.row()['dormant']


@pytest.mark.parametrize('stop', ['claim', 'legacy', 'preflight', 'sweep'])
@pytest.mark.parametrize('waited', [True, False])
def test_a_wait_ends_for_good_at_72_hours(capped, monkeypatch, stop, waited):
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    now = 10 * DAY
    capped.row().update(first_pending_at=now, due_at=now, task_due_at=now)
    monkeypatch.setattr(age_gate, 'conversation_created_at', lambda *_a, **_k: now - 71 * 3600)
    if waited:
        capped.store.rows[capped.taken(10)] = {'count': 1}
        assert capped.deliver(now=now) == 'deferred'
        now = capped.row()['due_at']
    monkeypatch.setattr(age_gate, 'conversation_created_at', lambda *_a, **_k: now - 73 * 3600)
    counted = skipped('expired')
    if stop == 'preflight':
        assert age_gate.park_if_expired(KEY, capped.row()['task_token'], now=now)
    elif stop == 'sweep':
        query = MagicMock()
        for name in ('where', 'order_by', 'limit', 'collection'):
            getattr(query, name).return_value = query
        query.stream.side_effect = lambda: [SimpleNamespace(id=KEY, to_dict=lambda: deepcopy(capped.row()))]
        monkeypatch.setattr(reprocess, 'get_firestore_client', lambda: query)
        reprocess.sweep(now=now + 1)
    elif stop == 'legacy':
        capped.row().update(deferred_reason=age_gate.LIVE_CUSTODY_DEFERRALS[0], deferred_since=now - 49 * 3600)
        assert capped.deliver(legacy=True, now=now) == 'parked'
    for _ in range(2):
        assert capped.deliver(now=now) == 'stale'
    assert age_gate.park_if_expired(KEY, capped.row()['task_token'], now=now)  # Parked already.
    assert age_gate.parked(capped.row()) and capped.row()['dormant'] and capped.told == []
    assert skipped('expired') == counted + waited
