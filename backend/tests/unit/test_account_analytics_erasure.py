"""A finished account deletion is erased from PostHog, repeated until nobody comes back, and never blocks the wipe."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

from google.cloud import firestore
import httpx
import pytest

from config import reliability_experiments
from database import account_deletion_analytics as erase_db
from database import account_deletion_transitions as transitions
from database import guarded_scan
from database import legal_holds
from services.users import account_analytics_erasure as erasure
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import omi_flags, reliability_flags
from utils.other import fsr_leader_lease

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
UID = 'uid-sensitive-42'
KEY = 'phx_secret_value'
ROW = ('account_deletions', UID)


ACCEPTED = {'wipe_intent_at': NOW - timedelta(days=30)}


def _row(**fields):
    """A finished deletion whose first request is due now."""
    armed = erase_db.armed_analytics_erase(ACCEPTED, NOW - erase_db.ANALYTICS_ERASE_FIRST_AFTER)
    return {**ACCEPTED, 'wipe_status': 'completed', 'wipe_completed_at': NOW, **armed, **fields}


def _accepted(found, **fields):
    counts = {'persons_found': found, 'persons_deleted': 0, 'persons_queued_for_deletion': found}
    return 202, {**counts, 'deletion_errors': [], **fields}


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(
        db=StrictFirestore({ROW: _row()}),
        now=NOW,
        answers=[],
        sent=[],
        people=[[UID]],
        lookup=None,
        page=None,
        looked_up=[],
        sign_in=False,
        hold=False,
        gate=[],
        admits=lambda uid: True,
        rule_age=0.0,
    )

    real_datetime = datetime

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return state.now

    def request(method, url, *, headers, timeout, json=None, params=None):
        if method == 'GET':
            state.looked_up.append((url, params, headers, timeout, list(state.gate)))
            if params:
                # As PostHog does: the asked id finds its person, and the list stops at 1000 ids.
                people = [(n, ids) for n, ids in enumerate(state.people) if params['distinct_id'] in ids]
                results = [{'id': f'person-{n}', 'distinct_ids': ids[:1000]} for n, ids in people]
                answer = state.lookup or (200, {'results': results})
            else:
                number = int(url.removesuffix('/').rpartition('-')[2])
                answer = state.page or (200, {'distinct_ids': state.people[number]})
        else:
            assert method == 'POST'
            state.sent.append((url, json, headers, timeout, list(state.gate)))
            answer = state.answers.pop(0) if state.answers else _accepted(1)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return httpx.Response(status, json=body) if body is not None else httpx.Response(status, text='<html>')

    @contextmanager
    def gate(uid):
        if state.hold in (True, uid):
            raise legal_holds.LegalHoldActive('held')
        state.gate.append('open')
        try:
            yield
        finally:
            state.gate.clear()

    def due(limit, *, after=None, firestore_client=None, now=None):
        rows = [data | {'uid': path[1]} for path, data in state.db.rows.items() if path[0] == 'account_deletions']
        rows = [row for row in rows if isinstance(row['analytics_erase_due_at'], real_datetime)]
        rows = [row for row in rows if row['analytics_erase_due_at'] <= state.now]
        return sorted(rows, key=lambda row: row['analytics_erase_due_at'])[:limit]

    def resolver(key, uid):
        assert key == 'account_analytics_erase'
        return state.admits(uid)

    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', resolver)
    monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda: state.rule_age)
    monkeypatch.setenv('POSTHOG_PERSON_ERASE_API_KEY', KEY)
    monkeypatch.setattr(erase_db, 'datetime', _Clock)
    monkeypatch.setattr(erase_db, 'account_deletion_firestore_client', lambda firestore_client=None: state.db)
    monkeypatch.setattr(
        erase_db, 'account_deletion_collection', lambda firestore_client=None: state.db.collection('account_deletions')
    )
    monkeypatch.setattr(erase_db, 'list_due_analytics_erases', due)
    monkeypatch.setattr(
        erasure, 'read_account_deletion_marker', lambda uid: state.db.rows.get(('account_deletions', uid))
    )
    monkeypatch.setattr(erasure, 'sign_in_exists', lambda uid: state.sign_in in (True, uid))
    monkeypatch.setattr(erasure.httpx, 'request', request)
    monkeypatch.setattr(legal_holds, 'read_legal_hold', lambda uid: {'active': state.hold == uid})
    monkeypatch.setattr(legal_holds, 'background_erase_gate', gate)
    monkeypatch.setattr(legal_holds, 'assert_background_erase_permitted', lambda uid: state.gate.append('renewed'))
    erasure._SCAN.reset()
    return state


def _complete(monkeypatch, before):
    written = {}
    monkeypatch.setattr(transitions, 'write_account_authority', lambda _tx, _ref, data, **_kw: written.update(data))
    db = StrictFirestore({ROW: before})
    assert transitions.mark_wipe_completed(
        db.transaction(), db.collection('account_deletions').document(UID), operation_id='op-1'
    )
    assert written['wipe_status'] == 'completed'
    return written


@pytest.mark.parametrize(
    'before',
    [
        {**ACCEPTED, 'wipe_status': 'running'},
        # The wipe ran again after a first request: the account is asked about again from the start.
        _row(wipe_status='running', analytics_erase_requests=1),
        {k: v for k, v in _row(wipe_status='running').items() if k != 'analytics_erase_due_at'},
    ],
    ids=['first completion', 'wiped again', 'stopped, then wiped again'],
)
def test_completing_a_wipe_arms_the_first_request(monkeypatch, before):
    written = _complete(monkeypatch, before)
    assert written['analytics_erase_due_at'] == written['wipe_completed_at'] + timedelta(days=1)
    assert (written['analytics_erase_requests'], written['analytics_erase_failures']) == (0, 0)


@pytest.mark.parametrize(
    'before',
    [
        # Reopened by the T+7 check, or by an Agent VM found late.
        {**ACCEPTED, 'wipe_completed_at': NOW - timedelta(days=7), 'post_delete_rewiped': True},
        # A marker from before deletions had a status, picked up for a late VM.
        {'reason': 'other', 'timestamp': NOW - timedelta(days=400)},
    ],
    ids=['completed before this shipped', 'legacy marker'],
)
def test_wiping_an_older_deletion_again_never_arms_it(monkeypatch, before):
    written = _complete(monkeypatch, {**before, 'wipe_status': 'running'})
    assert not [name for name in written if name.startswith('analytics_erase')]


def test_the_person_events_and_recordings_are_deleted_inside_the_hold_gate(world):
    assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 0}

    [(url, body, headers, timeout, gate)] = world.sent
    assert url == 'https://us.posthog.com/api/projects/302298/persons/bulk_delete/'
    assert body == {'distinct_ids': [UID], 'delete_events': True, 'delete_recordings': True}
    assert headers == {'Authorization': f'Bearer {KEY}'}
    # httpx tries every address of the host for `connect` seconds; the gate must outlive all of that.
    assert (timeout.connect, timeout.read) == (1.0, legal_holds.ERASE_RPC_SECONDS)
    assert gate == ['open', 'renewed']


@pytest.mark.parametrize('admits', [lambda _uid: False, None], ids=['not named', 'no rule'])
def test_nobody_is_erased_until_the_rule_admits_the_account(world, monkeypatch, caplog, admits):
    if admits is None:
        monkeypatch.setattr(reliability_experiments, '_resolver', None)
    else:
        world.admits = admits
    with caplog.at_level('INFO'):
        assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 0}
    assert world.sent == [] and world.looked_up == [], 'PostHog is not even asked'
    assert 'outcome=not_open' in caplog.text and UID not in caplog.text
    row = world.db.rows[ROW]
    assert row['analytics_erase_due_at'] == NOW + timedelta(hours=6)
    assert (row['analytics_erase_requests'], row['analytics_erase_failures']) == (0, 0)


def test_an_erase_waits_while_the_flag_store_cannot_be_read(world, monkeypatch):
    """The real flag cache, which keeps its last answer when a read fails. The erase must not go on with it."""
    clock, failing = [1000.0], []
    rule = {'active': True, 'rollout_percentage': 0, 'allow_uids': [UID]}

    def read(answer):
        if failing:
            raise TimeoutError('slow store')
        return answer

    store = SimpleNamespace(
        store_target=lambda: ('flags-project', '(default)'),
        flags_client=object,
        read_redis_version=lambda: None,
        read_version=lambda _client: read(1),
        read_all=lambda _client: read((1, {'account_analytics_erase': rule})),
    )
    monkeypatch.setattr(omi_flags, 'store', store)
    monkeypatch.setattr(omi_flags, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(omi_flags, '_cache', omi_flags._SnapshotCache())
    monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda: omi_flags._cache.age_seconds())
    monkeypatch.setattr(reliability_experiments, '_resolver', reliability_flags.admits)

    def run_at(moment):
        world.now = moment
        clock[0] += omi_flags.STORE_POLL_SECONDS
        assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 0}
        return len(world.sent)

    assert run_at(NOW) == 1
    failing.append(True)
    week = NOW + timedelta(days=7)
    assert run_at(week) == 1
    assert omi_flags.resolve('account_analytics_erase', UID).enabled, 'the last answer is still a yes'
    assert world.db.rows[ROW]['analytics_erase_due_at'] == week + timedelta(hours=6)
    failing.clear()
    assert run_at(week + timedelta(hours=6)) == 2


def test_only_the_admitted_account_is_erased_however_many_wait_before_it(world):
    waiting = {
        ('account_deletions', f'waits-{n}'): _row(analytics_erase_due_at=NOW - timedelta(hours=1)) for n in range(60)
    }
    world.db.rows.update(waiting)
    world.admits = lambda uid: uid == UID
    world.now = NOW + timedelta(minutes=5)
    for _ in range(3):
        erasure.reconcile_account_analytics_erases()
    assert [body['distinct_ids'] for _url, body, *_rest in world.sent] == [[UID]]


def test_the_requests_stop_when_the_rule_no_longer_admits_the_account(world):
    erasure.reconcile_account_analytics_erases()
    world.now, world.admits = NOW + timedelta(days=7), lambda _uid: False
    erasure.reconcile_account_analytics_erases()
    assert len(world.sent) == 1


OTHER = 'Other0Account0Of0The0Person0'
DEVICE_IDS = ['0193F0A1-7C2B-4D5E-8F60-1234567890AB', '$device:0193f0a1-7c2b-7d5e-8f60-1234567890ab']


def _stayed():
    return guarded_scan.ROWS.labels(loop='account_analytics_erase', outcome='stayed')._value.get()


@pytest.mark.parametrize(
    'people',
    [[], [[UID]], [[*DEVICE_IDS, UID]]],
    ids=['unknown to PostHog', 'one id', 'with device ids'],
)
def test_a_person_with_no_other_account_is_erased(world, people):
    world.people = people
    assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 0}

    persons = 'https://us.posthog.com/api/projects/302298/persons/'
    asked = [(persons, {'distinct_id': UID}), (f'{persons}person-0/', None)]
    assert [(url, params) for url, params, *_rest in world.looked_up] == asked[: 1 + len(people)]
    for _url, _params, headers, timeout, gate in world.looked_up:
        assert headers == {'Authorization': f'Bearer {KEY}'}
        assert (timeout.connect, timeout.read) == (1.0, legal_holds.ERASE_RPC_SECONDS)
        assert gate == ['open'], 'asked and erased inside the same hold gate'
    assert len(world.sent) == 1


@pytest.mark.parametrize(
    'other, marker, protect',
    [
        (OTHER, None, {}),
        ('short-test-account', None, {}),
        (f'account-{DEVICE_IDS[0]}-x', None, {}),
        (OTHER, _row(wipe_status='running'), {}),
        # Deleted before this shipped: those are left alone.
        (OTHER, {**ACCEPTED, 'wipe_status': 'completed', 'wipe_completed_at': NOW}, {}),
        (OTHER, _row(), {'hold': OTHER}),
        (OTHER, _row(), {'sign_in': OTHER}),
    ],
    ids=[
        'live',
        'live, unusual id',
        'live, id around a UUID',
        'still being deleted',
        'deleted long ago',
        'deleted but held',
        'signs in again',
    ],
)
def test_a_person_shared_with_another_account_is_not_erased_and_raises_the_alarm(world, caplog, other, marker, protect):
    # The other account is the last id of a person with more ids than PostHog lists.
    world.people = [[*DEVICE_IDS, UID, *(str(UUID(int=n)) for n in range(1200)), other]]
    if marker:
        world.db.rows[('account_deletions', other)] = {**marker, 'analytics_erase_due_at': NOW + timedelta(days=1)}
    for name, value in protect.items():
        setattr(world, name, value)
    before = _stayed()
    with caplog.at_level('INFO'):
        assert erasure.reconcile_account_analytics_erases() == {'handled': 0, 'failed': 0}

    assert world.sent == [] and _stayed() == before + 1
    assert 'event=account_deletion_recheck_failed stage=analytics_linked_account' in caplog.text
    assert UID not in caplog.text and other not in caplog.text
    row = world.db.rows[ROW]
    assert row['analytics_erase_linked_at'] == NOW and row['analytics_erase_due_at'] == NOW + timedelta(days=7)
    assert (row['analytics_erase_requests'], row['analytics_erase_failures']) == (0, 0)

    # Somebody separated the two in PostHog, so the next look erases the deleted one.
    world.people, world.now = [[UID]], NOW + timedelta(days=7)
    world.db.rows.pop(('account_deletions', other), None)
    erasure.reconcile_account_analytics_erases()
    assert [body['distinct_ids'] for _url, body, *_rest in world.sent] == [[UID]]


def test_a_person_shared_with_a_deleted_account_the_rule_does_not_admit_is_not_erased(world):
    world.people = [[UID, OTHER]]
    world.db.rows[('account_deletions', OTHER)] = _row(analytics_erase_due_at=NOW + timedelta(hours=1))
    world.admits = lambda uid: uid == UID
    assert erasure.reconcile_account_analytics_erases() == {'handled': 0, 'failed': 0}
    assert world.sent == []


def test_two_deleted_accounts_of_one_person_are_erased(world):
    world.people = [[UID, OTHER]]
    world.db.rows[('account_deletions', OTHER)] = _row()
    assert erasure.reconcile_account_analytics_erases() == {'handled': 2, 'failed': 0}
    assert [body['distinct_ids'] for _url, body, *_rest in world.sent] == [[UID], [OTHER]]


@pytest.mark.parametrize(
    'lookup, page, reason',
    [
        (httpx.ConnectTimeout('no route'), None, 'ConnectTimeout'),
        ((403, {}), None, 'http_403'),
        ((200, None), None, 'unreadable_answer'),
        ((200, {}), None, 'unreadable_answer'),
        ((200, {'results': None}), None, 'unreadable_answer'),
        ((200, {'results': [{}]}), None, 'unreadable_answer'),
        (None, httpx.ReadTimeout('slow'), 'ReadTimeout'),
        (None, (404, {}), 'http_404'),
        (None, (200, {}), 'unreadable_answer'),
        (None, (200, {'distinct_ids': []}), 'incomplete_answer'),
        (None, (200, {'distinct_ids': [OTHER]}), 'incomplete_answer'),
    ],
)
def test_nothing_is_erased_when_posthog_does_not_say_who_shares_the_person(world, caplog, lookup, page, reason):
    world.lookup, world.page = lookup, page
    with caplog.at_level('INFO'):
        assert erasure.reconcile_account_analytics_erases() == {'handled': 0, 'failed': 1}
    assert world.sent == []
    assert f'outcome=failed reason={reason} failures=1' in caplog.text and UID not in caplog.text
    assert world.db.rows[ROW]['analytics_erase_due_at'] == NOW + timedelta(minutes=5)


def _run_for(world, days, answers):
    """Run the loop every day; ``answers`` maps a day to what PostHog finds that day (nobody by default)."""
    asked = []
    for day in range(days):
        world.now = NOW + timedelta(days=day)
        world.answers = [answers.get(day, _accepted(0))]
        before = len(world.sent)
        erasure.reconcile_account_analytics_erases()
        asked += [day] * (len(world.sent) - before)
    return asked


def test_a_quiet_account_is_asked_about_every_week_for_90_days(world):
    assert _run_for(world, 200, {0: _accepted(1)}) == list(range(0, 92, 7))
    row = world.db.rows[ROW]
    assert row['analytics_erase_due_at'] is firestore.DELETE_FIELD
    assert row['analytics_erase_requests'] == 14


def test_a_person_that_comes_back_after_a_quiet_week_is_erased_again_and_marked(world, caplog):
    with caplog.at_level('INFO'):
        asked = _run_for(world, 14, {0: _accepted(1), 7: _accepted(0)})
        assert 'analytics_erase_returned_at' not in world.db.rows[ROW]
        assert 'outcome=returned' not in caplog.text
        asked += _run_for(world, 30, {14: _accepted(1)})
    assert asked == [0, 7, 14, 21, 28]
    # PostHog queues the event deletion once per person, so the later events are still there.
    assert world.db.rows[ROW]['analytics_erase_returned_at'] == NOW + timedelta(days=14)
    assert caplog.text.count('outcome=returned') == 1 and caplog.text.count('outcome=accepted') == 5
    assert UID not in caplog.text


def test_a_person_found_after_a_second_wipe_is_marked_too(world):
    _run_for(world, 1, {0: _accepted(1)})
    row = world.db.rows[ROW]
    world.db.rows[ROW] = {**row, **erase_db.armed_analytics_erase(row, NOW + timedelta(days=2))}
    _run_for(world, 5, {3: _accepted(1)})
    assert world.db.rows[ROW]['analytics_erase_returned_at'] == NOW + timedelta(days=3)


def test_an_account_still_sending_after_90_days_is_asked_about_until_it_stops(world):
    assert _run_for(world, 200, {91: _accepted(1), 98: _accepted(1)})[-2:] == [98, 105]


def test_a_lost_answer_does_not_end_the_requests(world):
    # PostHog erased the person but the answer never came, so the retry finds nobody.
    assert _run_for(world, 16, {7: httpx.ReadTimeout('slow')}) == [0, 7, 8, 15]


def test_a_lost_answer_after_90_days_does_not_end_the_requests(world):
    assert _run_for(world, 200, {91: httpx.ReadTimeout('slow')})[-3:] == [91, 92, 99]


def test_a_person_deleted_before_the_answer_counts_as_accepted(world):
    world.answers = [_accepted(1, persons_deleted=1, persons_queued_for_deletion=0)]
    assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 0}
    assert world.db.rows[ROW]['analytics_erase_requests'] == 1


@pytest.mark.parametrize(
    'answer, reason',
    [
        ((401, {}), 'http_401'),
        ((403, {}), 'http_403'),
        ((429, {}), 'http_429'),
        ((500, {}), 'http_500'),
        ((202, None), 'unreadable_answer'),
        ((202, {'detail': 'x'}), 'unreadable_answer'),
        (_accepted(1, persons_found=None), 'unreadable_answer'),
        (_accepted(1, persons_found='many'), 'unreadable_answer'),
        (_accepted(1, deletion_errors=[{'person': 'x'}]), 'partial'),
        (_accepted(1, persons_queued_for_deletion=0), 'partial'),
        (httpx.ReadTimeout('slow'), 'ReadTimeout'),
    ],
)
def test_a_failed_request_is_counted_retried_later_and_logged_without_the_account(world, caplog, answer, reason):
    world.answers = [answer]
    with caplog.at_level('INFO'):
        assert erasure.reconcile_account_analytics_erases() == {'handled': 0, 'failed': 1}

    row = world.db.rows[ROW]
    assert row['wipe_status'] == 'completed'
    assert row['analytics_erase_requests'] == 0 and row['analytics_erase_failures'] == 1
    assert row['analytics_erase_due_at'] == NOW + timedelta(minutes=5)
    assert f'outcome=failed reason={reason} failures=1' in caplog.text
    assert UID not in caplog.text and KEY not in caplog.text


def test_retries_slow_down_to_six_hours_and_raise_the_deletion_alarm(world, caplog):
    delays = []
    for _ in range(9):
        world.answers = [(500, {})]
        with caplog.at_level('ERROR'):
            erasure.reconcile_account_analytics_erases()
        due = world.db.rows[ROW]['analytics_erase_due_at']
        delays.append(int((due - world.now).total_seconds() // 60))
        assert ('event=account_deletion_recheck_failed stage=analytics' in caplog.text) is (len(delays) >= 5)
        world.now = due
    assert delays == [5, 10, 20, 40, 80, 160, 320, 360, 360]
    assert UID not in caplog.text

    erasure.reconcile_account_analytics_erases()
    assert world.db.rows[ROW]['analytics_erase_failures'] == 0


def test_one_failing_account_does_not_stop_the_next(world):
    world.db.rows[('account_deletions', 'second')] = _row(analytics_erase_due_at=NOW - timedelta(seconds=1))
    world.answers = [(500, {}), _accepted(1)]
    assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 1}


def test_a_held_account_is_not_sent_and_is_looked_at_again_tomorrow(world, caplog):
    world.hold = True
    with caplog.at_level('INFO'):
        assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 0}
    assert 'outcome=held' in caplog.text and UID not in caplog.text
    assert world.sent == []
    assert world.db.rows[ROW]['analytics_erase_due_at'] == NOW + timedelta(days=1)
    assert world.db.rows[ROW]['analytics_erase_requests'] == 0
    assert 'analytics_erase_linked_at' not in world.db.rows[ROW]

    world.hold, world.now = False, NOW + timedelta(days=1)
    erasure.reconcile_account_analytics_erases()
    assert len(world.sent) == 1


def test_an_account_that_can_sign_in_is_not_sent_and_is_looked_at_again_next_week(world, caplog):
    world.sign_in = True
    with caplog.at_level('INFO'):
        assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 0}
    assert 'outcome=sign_in_exists' in caplog.text and UID not in caplog.text
    assert world.sent == []
    assert world.db.rows[ROW]['analytics_erase_due_at'] == NOW + timedelta(days=7)


@pytest.mark.parametrize('fresh', [{'wipe_status': 'failed'}, None], ids=['reopened', 'gone'])
def test_a_wipe_that_is_not_complete_any_more_is_never_sent(world, monkeypatch, caplog, fresh):
    # The row changed after the scan read it, so only a read inside the hold gate sees it.
    monkeypatch.setattr(erasure, 'read_account_deletion_marker', lambda _uid: fresh if world.gate else _row())
    with caplog.at_level('INFO'):
        erasure.reconcile_account_analytics_erases()
    assert 'outcome=stopped' in caplog.text and UID not in caplog.text
    assert world.sent == []
    assert world.db.rows[ROW]['analytics_erase_due_at'] is firestore.DELETE_FIELD


def test_a_failed_sign_in_check_is_retried_not_sent(world, monkeypatch):
    def unavailable(_uid):
        raise ConnectionError('auth is down')

    monkeypatch.setattr(erasure, 'sign_in_exists', unavailable)
    assert erasure.reconcile_account_analytics_erases() == {'handled': 0, 'failed': 1}
    assert world.sent == []
    assert world.db.rows[ROW]['analytics_erase_due_at'] == NOW + timedelta(minutes=5)


def test_a_new_completion_during_the_request_keeps_its_own_first_request(world, monkeypatch, caplog):
    again = NOW + timedelta(seconds=3)

    answer = erasure.httpx.request

    def rearm(method, *args, **kwargs):
        if method == 'POST':
            world.db.rows[ROW] = _row(analytics_erase_due_at=again)
            world.answers = [_accepted(0)]
        return answer(method, *args, **kwargs)

    world.db.rows[ROW] = _row(wipe_completed_at=NOW - timedelta(days=91))
    monkeypatch.setattr(erasure.httpx, 'request', rearm)
    with caplog.at_level('INFO'):
        erasure.reconcile_account_analytics_erases()
    assert 'outcome=accepted' in caplog.text and 'finished=false' in caplog.text
    assert world.db.rows[ROW] == _row(analytics_erase_due_at=again)


def test_nothing_runs_without_the_key(world, monkeypatch):
    monkeypatch.setenv('POSTHOG_PERSON_ERASE_API_KEY', ' ')
    assert not erasure.analytics_erase_configured()
    assert erasure.reconcile_account_analytics_erases() == {}
    assert world.sent == [] and world.db.rows[ROW] == _row()


def test_the_gate_stays_closed_when_no_answer_came(world, monkeypatch):
    unanswered = []

    @contextmanager
    def request(uid):
        try:
            yield
        except erasure.AnalyticsEraseFailed:
            unanswered.append(uid)
            raise

    monkeypatch.setattr(legal_holds, 'background_erase_request', request)
    world.answers = [httpx.ReadTimeout('slow')]
    erasure.reconcile_account_analytics_erases()
    assert unanswered == [UID]


def test_the_loop_runs_under_its_own_lease():
    assert 'reconcile_account_analytics_erases' in fsr_leader_lease._LOOPS
