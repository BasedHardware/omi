"""Process now: an owner's press releases held audio inside a durable budget (SCA-6157)."""

from datetime import datetime, timezone
import threading
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database.batch_pipeline_allowance_hold import OWNERS, STATE
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from routers import users as route
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import admission, process_now
from utils.observability.stt_cap_dispatch import DispatchPath

UID = 'synthetic-owner'
KEY = privacy_owner_key(UID)
NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc).timestamp()
FREE = ('free', None)


def job(segment, capture, seconds=600, *, state=STATE, conversation='c1', owner=UID, **extra):
    return {
        'segment_id': segment,
        'owner_id': owner,
        'owner_key': privacy_owner_key(owner),
        'conversation_id': conversation,
        'capture_at': capture,
        'duration_seconds': seconds,
        'state': state,
        'priority': 1,
        'admitted_priority': 1,
        'enqueued_at': capture,
        'merge_pending': False,
        'attempt': 1,
        'allowance_held_at': capture,
        'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted', 'at': capture},
        **extra,
    }


def seeded(*jobs, state=None):
    store = MemoryStore()
    for row in jobs:
        store.rows['jobs', row['segment_id']] = row
    held = sum(1 for row in jobs if row['state'] == STATE and row['owner_id'] == UID)
    store.rows[OWNERS, KEY] = {'owner_key': KEY, 'owner_id': UID, 'active': True, 'held_count': held, 'revision': 1}
    if state:
        store.rows[OWNERS, KEY]['process_now'] = state
    return store


def reader(store):
    def read_jobs(_store, uid, conversation_id, *, limit, timeout):
        conversation_ids = None if conversation_id is None else [conversation_id]
        rows = [
            dict(row)
            for (table, _), row in store.rows.items()
            if table == 'jobs'
            and row['owner_id'] == uid
            and row['state'] == STATE
            and (conversation_ids is None or row['conversation_id'] in conversation_ids)
        ]
        return sorted(rows, key=lambda row: (row['capture_at'], row['segment_id']))[:limit]

    return read_jobs


def press(store, key='key-00000001', *, funding=FREE, conversation='c1', now=NOW):
    return process_now.process(store, UID, conversation, key, now, read_jobs=reader(store), funding=lambda uid: funding)


def test_a_press_releases_the_newest_units_first_and_marks_free_funding():
    store = seeded(job('old', 1), job('mid', 2), job('new', 3))
    outcome = press(store)
    assert outcome.status == 200
    assert outcome.body == {
        'released_count': 3,
        'released_seconds': 1800,
        'left_count': 0,
        'left_seconds': 0,
        'remaining_seconds': process_now.MONTHLY_FREE_SECONDS - 1800,
        'truncated': False,
    }
    for segment in ('old', 'mid', 'new'):
        row = store.rows['jobs', segment]
        assert row['state'] == 'ready'
        assert row['process_now'] == {'month': '2026-12', 'at': NOW}
        assert row['compute_decision'] == {'outcome': 'unattempted'}
    assert store.rows[OWNERS, KEY]['held_count'] == 0
    assert store.rows[OWNERS, KEY]['active'] is False
    assert 'running' not in store.rows[OWNERS, KEY]['process_now']


def test_the_monthly_limit_stops_at_the_first_unit_that_does_not_fit():
    big = process_now.MONTHLY_FREE_SECONDS - 700
    store = seeded(job('older', 1, 100), job('newest', 3, big), job('newer', 2, 800))
    outcome = press(store)
    # Newest (big) fits, newer (800s) does not, and the older small unit does not jump it.
    assert outcome.status == 200
    assert outcome.body['released_count'] == 1
    assert outcome.body['left_count'] == 2
    assert outcome.body['remaining_seconds'] == 700
    assert store.rows['jobs', 'newest']['state'] == 'ready'
    assert store.rows['jobs', 'newer']['state'] == STATE
    assert store.rows['jobs', 'older']['state'] == STATE
    assert 'process_now' not in store.rows['jobs', 'newer']


def test_a_spent_month_answers_402_and_a_new_month_reopens_it():
    store = seeded(
        job('a', 1),
        state={'month': '2026-12', 'seconds': process_now.MONTHLY_FREE_SECONDS},
    )
    assert press(store).status == 402
    assert store.rows['jobs', 'a']['state'] == STATE
    january = datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp()
    assert press(store, 'key-00000002', now=january).status == 200


def test_nothing_held_answers_404():
    assert press(seeded(job('a', 1), job('b', 2, state='dead'), job('x', 3, conversation='other'))).status == 200
    store = seeded(job('b', 2, state='dead'), job('q', 3, state='quarantined'))
    assert press(store).status == 404
    assert press(seeded()).status == 404
    store = seeded(job('a', 1, conversation='other'))
    assert press(store).status == 404
    assert store.rows['jobs', 'a']['state'] == STATE


def test_only_this_owners_held_units_are_released():
    store = seeded(job('mine', 1), job('theirs', 2, owner='someone-else'))
    assert press(store).body['released_count'] == 1
    assert store.rows['jobs', 'theirs']['state'] == STATE
    assert 'process_now' not in store.rows['jobs', 'theirs']


def test_the_same_key_replays_and_never_releases_or_charges_twice():
    store = seeded(job('a', 1), job('b', 2))
    first = press(store, 'key-00000001')
    spent = store.rows[OWNERS, KEY]['process_now']['seconds']
    store.rows['jobs', 'c'] = job('c', 3)
    store.rows[OWNERS, KEY]['held_count'] = 1
    replay = press(store, 'key-00000001')
    assert (replay.status, replay.body) == (200, first.body)
    assert store.rows['jobs', 'c']['state'] == STATE
    assert store.rows[OWNERS, KEY]['process_now']['seconds'] == spent
    # A different key is a new press.
    assert press(store, 'key-00000002').body['released_count'] == 1


def test_an_interleaved_key_is_still_replayed():
    store = seeded(job('a', 1))
    first = press(store, 'key-00000001')
    store.rows['jobs', 'b'] = job('b', 2)
    store.rows[OWNERS, KEY]['held_count'] = 1
    press(store, 'key-00000002')
    assert press(store, 'key-00000001').body == first.body


def test_a_running_press_blocks_another_key_until_its_lease_ends():
    store = seeded(job('a', 1), state={'running': {'token': 'old-run', 'until': NOW + 30}})
    assert press(store, 'key-00000002').status == 409
    assert press(store, 'key-00000001').status == 409  # the same key too, while the lease is active
    assert store.rows['jobs', 'a']['state'] == STATE
    assert press(store, 'key-00000002', now=NOW + 31).status == 200


def test_concurrent_presses_never_exceed_the_monthly_limit():
    unit = process_now.MONTHLY_FREE_SECONDS // 4
    store = seeded(*(job(f's{n}', n, unit) for n in range(8)))
    results = []

    def run(name):
        results.append(press(store, name))

    threads = [threading.Thread(target=run, args=(f'key-0000000{n}',)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    released = [row for (table, _), row in store.rows.items() if table == 'jobs' and row['state'] == 'ready']
    assert len(released) == 4
    assert store.rows[OWNERS, KEY]['process_now']['seconds'] == 4 * unit <= process_now.MONTHLY_FREE_SECONDS
    assert all(result.status in {200, 402, 409} for result in results)


def test_ordinary_funding_releases_within_the_allowance_without_a_marker():
    store = seeded(job('a', 1), job('b', 2), job('c', 3))
    outcome = press(store, funding=('ordinary', 1300))
    assert outcome.body['released_count'] == 2
    assert outcome.body['left_count'] == 1
    assert outcome.body['remaining_seconds'] == 100
    assert 'process_now' not in store.rows['jobs', 'c']
    assert store.rows[OWNERS, KEY].get('process_now', {}).get('seconds') is None
    unlimited = press(seeded(job('a', 1)), funding=('ordinary', None))
    assert unlimited.body['remaining_seconds'] is None


def test_a_paid_owner_with_no_minutes_gets_402_and_an_unreadable_allowance_503():
    store = seeded(job('a', 1))
    assert press(store, funding=('exhausted', 0)).status == 402
    assert press(store, funding=('unavailable', 0)).status == 503
    assert store.rows['jobs', 'a']['state'] == STATE


def test_a_privacy_fenced_unit_is_not_released_and_the_rest_continue(monkeypatch):
    store = seeded(job('a', 1), job('b', 2))
    fenced = []
    monkeypatch.setattr(store, 'quarantine_fenced', lambda segment, now: fenced.append(segment) or True, raising=False)
    original = process_now.Scheduler.release_allowance_in_transaction

    def blocked(tx, row, now, **kwargs):
        if row['segment_id'] == 'b':
            raise BatchPrivacyBlocked('account_deletion')
        return original(tx, row, now, **kwargs)

    monkeypatch.setattr(process_now.Scheduler, 'release_allowance_in_transaction', staticmethod(blocked))
    outcome = press(store)
    assert outcome.body['released_count'] == 1
    assert store.rows['jobs', 'b']['state'] == STATE
    assert fenced == ['b']


def test_an_expired_lease_stops_the_press_without_releasing():
    store = seeded(job('a', 1))
    calls = []

    def read(*args, **kwargs):
        store.rows[OWNERS, KEY]['process_now']['running'] = {'token': 'someone-else', 'until': NOW + 99}
        calls.append(1)
        return reader(store)(*args, **kwargs)

    outcome = process_now.process(store, UID, 'c1', 'key-00000001', NOW, read_jobs=read, funding=lambda uid: FREE)
    assert outcome.status == 409
    assert store.rows['jobs', 'a']['state'] == STATE


def test_the_read_bound_marks_the_answer_truncated():
    store = seeded(*(job(f's{n}', n, 1) for n in range(process_now.MAX_UNITS + 5)))
    outcome = press(store)
    assert outcome.body['truncated'] is True
    assert outcome.body['released_count'] <= process_now.MAX_UNITS


def test_the_switch_is_on_unless_off(monkeypatch):
    monkeypatch.delenv(process_now.SWITCH, raising=False)
    assert process_now.enabled()
    monkeypatch.setenv(process_now.SWITCH, 'off')
    assert not process_now.enabled()


# Admission: a released unit is funded by the press, not parked again.


@pytest.fixture
def refusing(monkeypatch):
    calls = []

    def refuse(uid, seconds, provider, *, lane, path):
        calls.append(uid)
        return False, 'allowance_exhausted'

    monkeypatch.setattr(admission, 'sync_admission', refuse)
    return calls


def admit(row, monkeypatch=None):
    return admission.batch_admission(row, 600, 'parakeet', path=DispatchPath.BATCH_GPU)


def test_admission_funds_a_unit_a_free_owner_released_this_month(refusing, monkeypatch):
    month = datetime.now(timezone.utc).strftime('%Y-%m')
    row = job('a', 1, state='ready', process_now={'month': month, 'at': 1})
    assert admit(row) == (True, 'entitled')
    assert refusing == []


def test_admission_does_not_fund_an_unmarked_or_stale_unit(refusing, monkeypatch):
    assert admit(job('a', 1, state='ready')) == (False, 'allowance_exhausted')
    assert admit(job('a', 1, state='ready', process_now={'month': '2020-01', 'at': 1})) == (
        False,
        'allowance_exhausted',
    )
    assert admit(job('a', 1, state='ready', process_now='yes')) == (False, 'allowance_exhausted')


def test_the_switch_off_stops_funding_released_units(refusing, monkeypatch):
    monkeypatch.setenv(process_now.SWITCH, 'off')
    month = datetime.now(timezone.utc).strftime('%Y-%m')
    assert admit(job('a', 1, state='ready', process_now={'month': month, 'at': 1})) == (False, 'allowance_exhausted')


# The route maps outcomes to the statuses the app already understands.


def client(monkeypatch, outcome):
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.auth.get_current_user_uid] = lambda: UID
    seen = []
    monkeypatch.setattr('database.batch_pipeline_store.FirestoreStore', lambda namespace: namespace)
    monkeypatch.setattr('utils.sync.stage.current_stage', lambda: 'dev')
    monkeypatch.setattr(process_now, 'process', lambda store, *args, **kwargs: seen.append((store, args)) or outcome)
    return TestClient(app), seen


@pytest.mark.parametrize('status', [402, 404, 409, 503])
def test_the_route_passes_statuses_through(monkeypatch, status):
    http, seen = client(monkeypatch, process_now.Outcome(status))
    response = http.post(
        '/v1/users/cloud-held-audio/process',
        headers={'Idempotency-Key': 'key-00000001'},
        json={'conversation_id': 'c1'},
    )
    assert response.status_code == status
    assert seen[0][0] == 'batch_pipeline_dev'
    assert seen[0][1][:3] == (UID, 'c1', 'key-00000001')


def test_the_route_returns_the_counts_and_needs_a_key_and_a_conversation(monkeypatch):
    body = {'released_count': 1, 'released_seconds': 60, 'left_count': 0, 'left_seconds': 0, 'remaining_seconds': None}
    http, _ = client(monkeypatch, process_now.Outcome(200, body))
    url = '/v1/users/cloud-held-audio/process'
    assert http.post(url, headers={'Idempotency-Key': 'key-00000001'}, json={'conversation_id': 'c1'}).json() == body
    assert http.post(url, json={'conversation_id': 'c1'}).status_code == 422
    assert http.post(url, headers={'Idempotency-Key': 'key-00000001'}, json={}).json() == body
    monkeypatch.setenv(process_now.SWITCH, 'off')
    assert (
        http.post(url, headers={'Idempotency-Key': 'key-00000001'}, json={'conversation_id': 'c1'}).status_code == 503
    )


def test_funding_reads_the_ordinary_allowance_then_the_plan(monkeypatch):
    from utils import funded_processing, stt_cap_dispatch

    def allowance(managed, remaining=None, reason='plan_allowance_exhausted'):
        return SimpleNamespace(managed=managed, remaining_seconds=remaining, reason=reason)

    for resolved, paid, expected in [
        (allowance(True, 90, 'plan_within_allowance'), True, ('ordinary', 90)),
        (allowance(False, 0, 'allowance_unavailable'), True, ('unavailable', 0)),
        (allowance(False), True, ('exhausted', 0)),
        (allowance(False), False, ('free', None)),
        # A free-plan owner with plan minutes left still spends the press budget.
        (allowance(True, 90, 'plan_within_allowance'), False, ('free', None)),
    ]:
        monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', lambda uid, *, lane, value=resolved: value)
        monkeypatch.setattr(funded_processing, 'paid_owner', lambda uid, value=paid: value)
        assert process_now._funding(UID) == expected


def test_a_second_press_reaches_units_beyond_the_first_page():
    store = seeded(*(job(f's{n}', n, 1) for n in range(process_now.MAX_UNITS + 10)))
    first = press(store, 'key-00000001')
    assert (first.body['released_count'], first.body['truncated']) == (process_now.MAX_UNITS, True)
    second = press(store, 'key-00000002')
    assert (second.body['released_count'], second.body['truncated']) == (10, False)
    assert press(store, 'key-00000003').status == 404


def test_the_conversation_query_filters_on_held_state():
    from database import batch_pipeline_admission_view as view

    class Query:
        def __init__(self):
            self.filters = []

        def where(self, field, op, value):
            self.filters.append((field, op, value))
            return self

        def select(self, fields):
            return self

        def limit(self, count):
            return self

        def stream(self, **kwargs):
            return []

    query = Query()
    store = SimpleNamespace(namespace='ns', client=SimpleNamespace(collection=lambda name: query))
    view.read_jobs(store, UID, ['c1'], limit=51, timeout=1.0, state=STATE)
    assert ('state', '==', STATE) in query.filters


def test_an_empty_body_releases_the_owners_units_in_capture_order_within_the_limits():
    store = seeded(job('a', 1, conversation='c1'), job('b', 2, conversation='c2'), job('x', 3, owner='other'))
    outcome = press(store, conversation=None)
    assert outcome.status == 200 and outcome.body['released_count'] == 2
    assert store.rows['jobs', 'x']['state'] == STATE
    spent = process_now.MONTHLY_FREE_SECONDS - 100
    store = seeded(
        job('a', 1, 600, conversation='c1'),
        job('b', 2, 600, conversation='c2'),
        state={'month': '2026-12', 'seconds': spent},
    )
    outcome = press(store, conversation=None)
    assert outcome.status == 402 and store.rows['jobs', 'a']['state'] == STATE


def test_an_expired_lease_is_fenced_off_by_a_new_run_token():
    store = seeded(job('a', 1), job('b', 2))
    state = {'running': {'token': 'old-run', 'until': NOW - 1}}
    store.rows[OWNERS, KEY]['process_now'] = state
    assert press(store).status == 200
    # The old run, still alive, cannot release anything under its replaced token.
    store.rows['jobs', 'c'] = job('c', 3)
    store.rows[OWNERS, KEY]['held_count'] = 1
    assert process_now._release_one(store, 'c', UID, 'c1', KEY, 'old-run', NOW, 'free', None) == 'lost'
    assert store.rows['jobs', 'c']['state'] == STATE


def test_a_retained_capture_stays_held_and_uncharged(monkeypatch):
    from database.batch_pipeline_recovery_fence import RetainedCapture

    def retained(tx, row):
        if row['segment_id'] == 'b':
            raise RetainedCapture()

    monkeypatch.setattr(process_now, 'check_record_retention', retained)
    store = seeded(job('a', 1), job('b', 2))
    outcome = press(store)
    assert outcome.body['released_count'] == 1
    assert store.rows['jobs', 'b']['state'] == STATE
    assert 'process_now' not in store.rows['jobs', 'b']
    assert store.rows[OWNERS, KEY]['process_now']['seconds'] == 600
