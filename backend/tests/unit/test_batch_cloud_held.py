"""SCA-6157 C: phone-first intake, the cloud-held summary and manual processing ("Process now")."""

from dataclasses import replace
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config.batch_pipeline import Priority
from database import batch_idle_backlog
from database import batch_pipeline_cloud_held as held_reads
from database.batch_pipeline_allowance_hold import OWNERS, STATE, IntakeRefusal
from database.batch_pipeline_intake import keep_on_device
from database.batch_pipeline_staging import artifact_id
from models.users import CloudHeldAudio, UserSubscriptionResponse
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import cloud_held, intake, keep_on_device as kept
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.sync.record_token_lease import accepted_response

UID = 'synthetic-owner'
KEY = owner_key(UID)
NOW = datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp()


# ---------------------------------------------------------------- section 2: phone-first intake


def staged_upload(store, *, aliases=()):
    works = [
        replace(item(f'unit-{index}', owner=UID, capture=index), audio_uri=f'gs://synthetic/unit-{index}#1')
        for index in range(2)
    ]
    for work in works:
        store.rows['artifacts', artifact_id(work.segment_id, work.audio_uri)] = {
            'owner_id': UID,
            'segment_id': work.segment_id,
            'uri': work.audio_uri,
            'kind': 'audio',
            'write_pending_until': datetime.fromtimestamp(NOW + 600, timezone.utc),
        }
    return works, {segment: {'segment_id': 'source'} for segment in aliases}


def keep(store, works, aliases, refusal):
    return keep_on_device(
        store,
        works,
        uid=UID,
        job_id='bp_kept',
        content_id='content',
        total_files=1,
        lane='fresh',
        source_aliases=aliases,
        refusal=refusal,
        now=NOW,
    )


def test_kept_upload_writes_only_its_receipt_and_releases_staged_audio_now():
    store = MemoryStore()
    works, aliases = staged_upload(store, aliases=('unit-1',))
    store.rows['allowance_holds', KEY] = {'generation': 'g', 'cutoff': 1.0}
    assert keep(store, works, aliases, IntakeRefusal(NOW, ('g', 1.0)))

    released = store.rows['artifacts', artifact_id('unit-0', works[0].audio_uri)]
    assert released['cleanup_after'] == datetime.fromtimestamp(NOW, timezone.utc)
    assert 'write_pending_until' not in released  # Upload custody ended; the retention sweeper deletes it.
    alias = store.rows['artifacts', artifact_id('unit-1', works[1].audio_uri)]
    assert 'cleanup_after' not in alias  # A source alias's audio belongs to another unit.
    receipt = store.rows['intakes', 'bp_kept']
    assert receipt['kept_on_device_at'] == NOW and receipt['segment_ids'] == []
    assert not any(table in {'jobs', 'content'} for table, _ in store.rows)
    assert store.rows['allowance_holds', KEY].get('held_count') is None  # Nothing parked.


def test_a_release_check_crossing_the_probe_admits_normally():
    store = MemoryStore()
    works, aliases = staged_upload(store)
    store.rows['allowance_holds', KEY] = {'generation': 'g', 'cutoff': 1.0, 'draining': True}
    before = dict(store.rows)
    assert not keep(store, works, aliases, IntakeRefusal(NOW, ('g', 1.0)))
    assert store.rows == before


def test_status_poll_answers_kept_on_device(monkeypatch):
    from utils.sync import held_audio_summary

    store = MemoryStore()
    works, aliases = staged_upload(store)
    keep(store, works, aliases, IntakeRefusal(NOW, (None, None)))
    monkeypatch.setattr(kept.time, 'time', lambda: 1_764_400_000)
    monkeypatch.setattr(held_audio_summary, 'next_utc_month_start', lambda now=None: 1_764_547_200)
    status = intake.durable_status(store, UID, 'bp_kept')
    assert status['status'] == 'kept_on_device' and status['reason_code'] == 'keep_on_device'
    assert status['retry_after'] == 147_200 and status['poll_after_ms'] == 0
    assert status['result'] is None and status['total_segments'] == 2 and status['processed_segments'] == 0
    with pytest.raises(Exception) as denied:
        intake.durable_status(store, 'someone-else', 'bp_kept')
    assert getattr(denied.value, 'status_code', None) == 403


def test_kept_upload_response_is_a_refusal_not_custody():
    response = kept.kept_on_device_response(
        kept.kept_on_device_status('bp_kept', {'lane': 'fresh', 'total_files': 1, 'total_segments': 2})
    )
    body = json.loads(response.body)
    assert response.status_code == 202
    assert body['status'] == 'kept_on_device' and body['reason_code'] == 'keep_on_device'
    assert body['poll_after_ms'] == 0 and body['retry_after'] >= 0
    assert not accepted_response(response)


PLAIN = (False, None, None, None, None, None, None)


@pytest.mark.parametrize(
    'phone_first,entitlement,provider,server_held,switch,expected',
    [
        (True, 'free', False, PLAIN, None, True),
        (False, 'free', False, PLAIN, None, False),  # Old client: parks as before.
        (True, 'paid', False, PLAIN, None, False),
        (True, 'trial', False, PLAIN, None, False),
        (True, 'unknown', False, PLAIN, None, False),
        (True, 'free', True, PLAIN, None, False),
        (True, 'free', False, (True, *PLAIN[1:]), None, False),  # Record custody has no phone copy.
        (True, 'free', False, (*PLAIN[:6], '2026-11'), None, False),  # Funded-period re-entry.
        (True, 'free', False, PLAIN, 'off', False),
        (True, 'free', False, PLAIN, 'false', True),  # Only 'off' disables.
    ],
)
def test_only_a_plain_free_phone_first_upload_stays_on_the_phone(
    monkeypatch, phone_first, entitlement, provider, server_held, switch, expected
):
    if switch is None:
        monkeypatch.delenv('BATCH_ALLOWANCE_KEEP_ON_DEVICE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('BATCH_ALLOWANCE_KEEP_ON_DEVICE_ENABLED', switch)
    assert (
        kept.keeps_on_device(
            phone_first,
            {'upload_entitlement': entitlement},
            provider=provider,
            server_held=server_held,
        )
        is expected
    )


# ---------------------------------------------------------------- sections 3-4: summary and manual process


def held_jobs(store):
    return [v for (table, _), v in store.rows.items() if table == 'jobs' and v['state'] == STATE]


@pytest.fixture
def parked(monkeypatch):
    """Five 30 s units parked behind the allowance, captured at 1..5, the last two in one conversation."""
    store = MemoryStore()
    queue = Scheduler(store)
    for index in range(1, 6):
        work = item(f'held-{index}', owner=UID, capture=index, duration=30)
        if index >= 4:
            work = replace(work, conversation_id='conversation-b')
        queue.enqueue(work, 0)
    for _ in range(5):
        lease = queue.pull(1)[0]
        assert queue.defer(lease.item.segment_id, lease.token, 2, held_reason='allowance_exhausted')
    assert len(held_jobs(store)) == 5 and store.rows['allowance_holds', KEY]['held_count'] == 5

    def totals(_store, key, *, timeout):
        rows = [row for row in held_jobs(store) if row['owner_key'] == key]
        return len(rows), float(sum(row['duration_seconds'] for row in rows))

    def jobs(**match):
        rows = [
            v
            for (table, _), v in store.rows.items()
            if table == 'jobs' and all(v.get(field) == value for field, value in match.items())
        ]
        # Ordered before any limit, as the indexed queries are.
        return sorted(rows, key=lambda row: (row['capture_at'], row['segment_id']), reverse=True)

    def page(rows, after, limit):
        if after is not None:
            rows = [row for row in rows if (row['capture_at'], row['segment_id']) < tuple(after)]
        return [dict(row) for row in rows[:limit]]

    def queued(**match):
        return jobs(priority=Priority.BACKLOG, state='ready', **match)

    def newest_held(_store, key, after, limit, *, timeout):
        return page(jobs(state=STATE, owner_key=key), after, limit)

    def newest_backlog(_store, key, after, limit, *, timeout):
        return page(queued(owner_key=key), after, limit)

    def conversation_held(_store, uid, conversation_id, *, timeout):
        rows = jobs(state=STATE, owner_id=uid, conversation_id=conversation_id)
        return page(rows, None, held_reads.CONVERSATION_LIMIT + 1)

    def conversation_backlog(_store, uid, conversation_id, *, timeout):
        rows = queued(owner_id=uid, conversation_id=conversation_id)
        return page(rows, None, held_reads.CONVERSATION_LIMIT + 1)

    def owner_processing(_store, key):
        return any(row['state'] in ('ready', 'leased') for row in jobs(owner_key=key, priority=Priority.BACKLOG))

    monkeypatch.setattr(held_reads, 'held_totals', totals)
    monkeypatch.setattr(held_reads, 'newest_held_page', newest_held)
    monkeypatch.setattr(held_reads, 'newest_backlog_page', newest_backlog)
    monkeypatch.setattr(held_reads, 'conversation_held', conversation_held)
    monkeypatch.setattr(held_reads, 'conversation_backlog', conversation_backlog)
    monkeypatch.setattr(batch_idle_backlog, 'owner_processing', owner_processing)
    monkeypatch.delenv('BATCH_ALLOWANCE_CLOUD_HELD_ENABLED', raising=False)
    return store


@pytest.fixture(autouse=True)
def fresh_backlog_cache():
    cloud_held._backlog_seen.clear()
    yield
    cloud_held._backlog_seen.clear()


def to_backlog(store, segment):
    """D's idle release: a closed-month held unit moves to the BACKLOG lane (captures here are 1970)."""
    assert store.run(lambda tx: Scheduler.release_backlog_in_transaction(tx, tx.get('jobs', segment), NOW))
    assert store.rows['jobs', segment]['priority'] == Priority.BACKLOG


def run(store, key='request-0001', *, budget=60.0, conversation_id=None, clock=NOW, **kwargs):
    return cloud_held.process(
        UID,
        key,
        conversation_id=conversation_id,
        store=store,
        budget_of=lambda uid: budget,
        clock=lambda: clock,
        **kwargs,
    )


def state(store, segment):
    return store.rows['jobs', segment]['state']


def test_newest_units_are_released_while_they_fit_the_remaining_allowance(parked):
    result = run(parked, budget=75.0)
    assert result == {
        'released_count': 2,
        'released_seconds': 60,
        'left_count': 3,
        'left_seconds': 90,
        'remaining_seconds': 15,
        'truncated': False,
    }
    assert state(parked, 'held-5') == state(parked, 'held-4') == 'ready'
    assert {state(parked, f'held-{index}') for index in (1, 2, 3)} == {STATE}
    assert parked.rows['jobs', 'held-5']['allowance_manual_release_at'] == NOW
    assert parked.rows['allowance_holds', KEY]['held_count'] == 3


def test_an_unlimited_allowance_releases_everything_within_the_request_bound(parked, monkeypatch):
    monkeypatch.setattr(cloud_held, 'MAX_UNITS_PER_RUN', 3)
    result = run(parked, budget=None)
    assert result['released_count'] == 3 and result['remaining_seconds'] is None and result['truncated']
    assert state(parked, 'held-2') == STATE  # Oldest stay held until the app asks again.


def test_a_spent_allowance_answers_402_and_reads_no_rows(parked, monkeypatch):
    monkeypatch.setattr(held_reads, 'newest_held_page', lambda *a, **kw: pytest.fail('read rows'))
    with pytest.raises(cloud_held.BudgetExhausted):
        run(parked, budget=0.0)
    assert len(held_jobs(parked)) == 5
    assert parked.rows['allowance_holds', KEY]['manual_process']['lease_until'] == 0.0  # Lease freed.


def test_the_newest_unit_not_fitting_is_402_and_never_skipped_for_an_older_one(parked):
    with pytest.raises(cloud_held.BudgetExhausted):
        run(parked, budget=29.0)
    assert len(held_jobs(parked)) == 5


def test_nothing_held_is_404(parked, monkeypatch):
    monkeypatch.setattr(held_reads, 'held_totals', lambda *a, **kw: (0, 0.0))
    with pytest.raises(cloud_held.NothingHeld):
        run(parked)
    with pytest.raises(cloud_held.NothingHeld):
        run(parked, conversation_id='no-such-conversation')


def test_repeating_the_key_replays_the_result_and_releases_nothing_more(parked):
    first = run(parked, budget=30.0)
    again = run(parked, budget=30.0)
    assert again == first and len(held_jobs(parked)) == 4


def test_a_second_run_subtracts_seconds_released_but_not_yet_charged(parked):
    run(parked, 'request-0001', budget=30.0)
    with pytest.raises(cloud_held.BudgetExhausted):
        run(parked, 'request-0002', budget=30.0, clock=NOW + 60)
    assert cloud_held.summary(UID, store=parked, now=NOW + 60)['processing'] is True
    # After the pending window the allowance read is trusted again.
    later = NOW + cloud_held.PENDING_SECONDS + 1
    assert run(parked, 'request-0003', budget=30.0, clock=later)['released_count'] == 1


def test_a_concurrent_run_is_409(parked):
    parked.rows['allowance_holds', KEY]['manual_process'] = {'key': 'other-run', 'lease_until': NOW + 60}
    with pytest.raises(cloud_held.InProgress):
        run(parked)


def test_process_on_open_releases_only_that_conversation(parked):
    result = run(parked, conversation_id='conversation-b', budget=600.0)
    assert result['released_count'] == 2 and result['left_count'] == 0
    assert state(parked, 'held-3') == STATE


def test_process_now_pulls_back_backlog_queued_units_in_newest_first_order(parked):
    to_backlog(parked, 'held-2')
    admitted = parked.rows['jobs', 'held-2']['admitted_priority']
    result = run(parked, budget=120.0)
    # Newest first across both: 5, 4, 3 (held) then 2 (queued in BACKLOG); 1 stays held.
    assert result['released_count'] == 4 and result['left_count'] == 1 and result['remaining_seconds'] == 0
    job = parked.rows['jobs', 'held-2']
    assert job['state'] == 'ready' and job['priority'] == admitted and 'idle_backlog' not in job
    assert job['allowance_manual_release_at'] == NOW
    assert state(parked, 'held-1') == STATE
    assert parked.rows['allowance_holds', KEY]['held_count'] == 1  # D already decremented for held-2.


def test_a_unit_a_worker_already_leased_from_backlog_is_never_pulled_back(parked, monkeypatch):
    to_backlog(parked, 'held-5')
    stale = dict(parked.rows['jobs', 'held-5'])  # The run read it while still queued...
    parked.rows['jobs', 'held-5'].update(state='leased', token='worker')  # ...then a worker leased it.
    monkeypatch.setattr(held_reads, 'newest_backlog_page', lambda _s, key, after, limit, **kw: [] if after else [stale])
    result = run(parked, budget=600.0)
    assert result['released_count'] == 4  # held-4..held-1; held-5 runs once, in BACKLOG.
    job = parked.rows['jobs', 'held-5']
    assert job['state'] == 'leased' and job['priority'] == Priority.BACKLOG and job['idle_backlog']
    assert 'allowance_manual_release_at' not in job


def test_summary_reports_processing_while_d_holds_units_in_backlog_even_with_none_held(parked):
    for index in range(1, 6):
        to_backlog(parked, f'held-{index}')
    assert parked.rows['allowance_holds', KEY]['held_count'] == 0
    assert cloud_held.summary(UID, store=parked, now=NOW) == {'count': 0, 'seconds': 0, 'processing': True}
    parked.rows['jobs', 'held-5']['state'] = 'leased'
    cloud_held._backlog_seen.clear()
    assert cloud_held.summary(UID, store=parked, now=NOW)['processing'] is True
    for index in range(1, 6):
        parked.rows['jobs', f'held-{index}']['state'] = 'done'
    cloud_held._backlog_seen.clear()
    assert cloud_held.summary(UID, store=parked, now=NOW) is None


def test_summary_skips_the_backlog_lookup_while_a_manual_run_is_pending(parked, monkeypatch):
    run(parked, budget=30.0)
    monkeypatch.setattr(batch_idle_backlog, 'owner_processing', lambda *a: pytest.fail('looked up backlog'))
    assert cloud_held.summary(UID, store=parked, now=NOW)['processing'] is True


def test_backlog_pages_are_walked_newest_first_across_page_boundaries(parked, monkeypatch):
    # F1: queued units are read ordered before the limit, page after page.
    monkeypatch.setattr(held_reads, 'PAGE_SIZE', 2)
    for index in (1, 2, 4):
        to_backlog(parked, f'held-{index}')
    order = []
    release, reclaim = cloud_held._release_one, cloud_held._reclaim_one

    def spying(real):
        def move(store, key, segment, request_key, now):
            order.append(segment)
            return real(store, key, segment, request_key, now)

        return move

    monkeypatch.setattr(cloud_held, '_release_one', spying(release))
    monkeypatch.setattr(cloud_held, '_reclaim_one', spying(reclaim))
    result = run(parked, budget=None)
    assert order == ['held-5', 'held-4', 'held-3', 'held-2', 'held-1']
    assert result['released_count'] == 5 and result['left_count'] == 0


def test_conversation_scope_reads_only_eligible_units_and_flags_more_than_one_request(parked, monkeypatch):
    # F2: rows in other states never crowd held units out of the limit.
    parked.rows['jobs', 'held-4']['state'] = 'done'
    result = run(parked, conversation_id='conversation-b', budget=600.0)
    assert result['released_count'] == 1 and not result['truncated']
    to_backlog(parked, 'held-1')
    parked.rows['jobs', 'held-1']['conversation_id'] = 'conversation-c'
    parked.rows['jobs', 'held-2']['conversation_id'] = 'conversation-c'
    parked.rows['jobs', 'held-3']['conversation_id'] = 'conversation-c'
    monkeypatch.setattr(held_reads, 'CONVERSATION_LIMIT', 1)
    result = run(parked, 'request-0002', conversation_id='conversation-c', budget=600.0)
    # Newest of each kind fits the per-request read; the response says to ask again.
    assert result['released_count'] == 2 and result['truncated']


def test_replay_and_unknown_owners_answer_before_any_query(parked, monkeypatch):
    # F3: a retried key and an owner never held cost one hold-row read.
    first = run(parked, budget=30.0)
    for name in ('held_totals', 'newest_held_page', 'newest_backlog_page', 'conversation_held', 'conversation_backlog'):
        monkeypatch.setattr(held_reads, name, lambda *a, **kw: pytest.fail('queried'))

    def no_budget(uid):
        raise AssertionError('allowance read')

    assert cloud_held.process(UID, 'request-0001', store=parked, budget_of=no_budget, clock=lambda: NOW) == first
    with pytest.raises(cloud_held.NothingHeld):
        cloud_held.process('never-held', 'request-0009', store=parked, budget_of=no_budget, clock=lambda: NOW)


def test_process_route_is_rate_limited_per_user():
    from routers import users
    from utils import rate_limit_config

    assert rate_limit_config.get_effective_limit('users:cloud_held_process') == (12, 60)
    assert 'users:cloud_held_process' in rate_limit_config.BOOST_EXEMPT_POLICIES
    route = next(r for r in users.router.routes if getattr(r, 'path', '') == '/v1/users/cloud-held-audio/process')
    assert any(d.call is users._cloud_held_process_uid for d in route.dependant.dependencies)


def test_summary_remembers_the_backlog_lookup_for_a_minute(parked, monkeypatch):
    # F5: repeated subscription polls do not repeat D's query on this instance.
    calls = []
    monkeypatch.setattr(batch_idle_backlog, 'owner_processing', lambda store, key: calls.append(key) or True)
    clock = [1000.0]
    monkeypatch.setattr(cloud_held.time, 'monotonic', lambda: clock[0])
    assert cloud_held.summary(UID, store=parked, now=NOW)['processing'] is True
    assert cloud_held.summary(UID, store=parked, now=NOW)['processing'] is True
    assert calls == [KEY]
    clock[0] += cloud_held.BACKLOG_CACHE_SECONDS + 1
    cloud_held.summary(UID, store=parked, now=NOW)
    assert calls == [KEY, KEY]


def test_summary_answers_processing_from_an_in_flight_run_without_a_lookup(parked, monkeypatch):
    # F6: a lease held by a running Process skips D's query.
    parked.rows['allowance_holds', KEY]['manual_process'] = {'key': 'other-run', 'lease_until': NOW + 60}
    monkeypatch.setattr(batch_idle_backlog, 'owner_processing', lambda *a: pytest.fail('looked up backlog'))
    assert cloud_held.summary(UID, store=parked, now=NOW)['processing'] is True


@pytest.mark.parametrize('quarantined', [True, False])
def test_a_privacy_blocked_unit_goes_to_the_erasure_quarantine(parked, monkeypatch, quarantined):
    # F7: never released and never silently dropped; erasure's fence decides.
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    fenced = []
    monkeypatch.setattr(parked, 'quarantine_fenced', lambda segment, now: fenced.append(segment) or quarantined)
    real = Scheduler.release_allowance_in_transaction

    def blocked(tx, job, now, **kw):
        if job['segment_id'] == 'held-5':
            raise BatchPrivacyBlocked('account_deleted')
        return real(tx, job, now, **kw)

    monkeypatch.setattr(Scheduler, 'release_allowance_in_transaction', staticmethod(blocked))
    result = run(parked, budget=60.0)
    assert fenced == ['held-5']
    assert result['released_count'] == 2  # held-4 and held-3; held-5 spent no allowance.
    held = 2 if quarantined else 3
    assert parked.rows['allowance_holds', KEY]['held_count'] == held and result['left_count'] == held


def test_allowance_unavailable_is_503_and_frees_the_lease(parked):
    def unavailable(uid):
        raise cloud_held.Unavailable('allowance unavailable')

    with pytest.raises(cloud_held.Unavailable):
        cloud_held.process(UID, 'request-0001', store=parked, budget_of=unavailable, clock=lambda: NOW)
    assert parked.rows['allowance_holds', KEY]['manual_process']['lease_until'] == 0.0


def test_budget_reads_the_same_funded_batch_allowance_as_admission(monkeypatch):
    from utils import stt_cap_dispatch
    from utils.transcription_allowance import TranscriptionAllowance

    calls = []

    def funded(uid, **kwargs):
        calls.append(kwargs)
        return answer

    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', funded)
    answer = TranscriptionAllowance('managed', 1200, 'resolved')
    assert cloud_held._budget(UID) == 1200.0
    assert calls == [{'lane': 'batch', 'ready_usage_only': True}]
    answer = TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted')
    assert cloud_held._budget(UID) == 0.0
    answer = TranscriptionAllowance('managed', None, 'unlimited')
    assert cloud_held._budget(UID) is None


def test_summary_counts_held_units_and_seconds(parked):
    assert cloud_held.summary(UID, store=parked, now=NOW) == {'count': 5, 'seconds': 150, 'processing': False}


def test_summary_reads_nothing_more_without_a_hold_row_or_with_the_switch_off(parked, monkeypatch):
    monkeypatch.setattr(held_reads, 'held_totals', lambda *a, **kw: pytest.fail('aggregated'))
    assert cloud_held.summary('nobody-held', store=parked, now=NOW) is None
    monkeypatch.setenv('BATCH_ALLOWANCE_CLOUD_HELD_ENABLED', 'off')
    assert cloud_held.summary(UID, store=parked, now=NOW) is None
    with pytest.raises(cloud_held.NothingHeld):
        run(parked)


def test_subscription_omits_cloud_held_audio_when_unset():
    response = UserSubscriptionResponse.model_construct()
    assert 'cloud_held_audio' not in UserSubscriptionResponse.serialize_optional_held_audio(
        response, lambda _: {'cloud_held_audio': None}
    )
    assert CloudHeldAudio(count=1, seconds=30).model_dump() == {'count': 1, 'seconds': 30, 'processing': False}


# ---------------------------------------------------------------- routes


@pytest.fixture
def client(monkeypatch):
    from routers import users
    from utils.other import endpoints as auth

    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    app.dependency_overrides[users._cloud_held_process_uid] = lambda: UID
    return TestClient(app), users


@pytest.mark.parametrize(
    'error,status,code',
    [
        (cloud_held.NothingHeld, 404, 'nothing_held'),
        (cloud_held.BudgetExhausted, 402, 'usage_budget_exhausted'),
        (cloud_held.InProgress, 409, 'in_progress'),
        (cloud_held.Unavailable, 503, 'unavailable'),
    ],
)
def test_process_route_maps_outcomes_to_the_contract(client, monkeypatch, error, status, code):
    http, users = client

    def raising(*args, **kwargs):
        raise error()

    monkeypatch.setattr(users.cloud_held, 'process', raising)
    response = http.post('/v1/users/cloud-held-audio/process', json={}, headers={'Idempotency-Key': 'request-0001'})
    assert response.status_code == status and response.json() == {'error': code}


def test_process_route_passes_the_key_and_conversation(client, monkeypatch):
    http, users = client
    seen = {}

    def fake(uid, request_key, *, conversation_id=None):
        seen.update(uid=uid, key=request_key, conversation=conversation_id)
        return {
            'released_count': 1,
            'released_seconds': 30,
            'left_count': 0,
            'left_seconds': 0,
            'remaining_seconds': None,
            'truncated': False,
        }

    monkeypatch.setattr(users.cloud_held, 'process', fake)
    response = http.post(
        '/v1/users/cloud-held-audio/process',
        json={'conversation_id': 'conversation-b'},
        headers={'Idempotency-Key': 'request-0001'},
    )
    assert response.status_code == 200 and response.json()['remaining_seconds'] is None
    assert seen == {'uid': UID, 'key': 'request-0001', 'conversation': 'conversation-b'}
    assert http.post('/v1/users/cloud-held-audio/process', json={}).status_code == 422  # Key required.
    no_body = http.post('/v1/users/cloud-held-audio/process', headers={'Idempotency-Key': 'request-0002'})
    assert no_body.status_code == 200 and seen['conversation'] is None


def test_cloud_held_audio_is_attached_only_when_present_and_fails_open(client, monkeypatch):
    _, users = client
    response = SimpleNamespace(cloud_held_audio=None)
    monkeypatch.setattr(users.cloud_held, 'summary', lambda uid: None)
    users._attach_cloud_held_audio(response, UID)
    assert response.cloud_held_audio is None

    def broken(uid):
        raise RuntimeError('index not ready')

    monkeypatch.setattr(users.cloud_held, 'summary', broken)
    users._attach_cloud_held_audio(response, UID)
    assert response.cloud_held_audio is None

    held = {'count': 2, 'seconds': 60, 'processing': True}
    monkeypatch.setattr(users.cloud_held, 'summary', lambda uid: held)
    users._attach_cloud_held_audio(response, UID)
    assert response.cloud_held_audio.model_dump() == held


async def test_kept_answer_is_none_without_a_refusal_or_when_the_fence_moved(monkeypatch):
    store = MemoryStore()
    works, aliases = staged_upload(store)
    arguments = dict(
        phone_first=True,
        intake_context={'upload_entitlement': 'free'},
        provider=False,
        server_held=PLAIN,
        uid=UID,
        job_id='bp_kept',
        content_id='content',
        total_files=1,
        lane='fresh',
    )
    assert await kept.kept_on_device_answer(store, None, works, aliases, **arguments) is None
    store.rows['allowance_holds', KEY] = {'generation': 'g', 'cutoff': 1.0, 'token': 'release-check'}
    stale = IntakeRefusal(NOW, ('g', 1.0))
    assert await kept.kept_on_device_answer(store, stale, works, aliases, **arguments) is None
    del store.rows['allowance_holds', KEY]['token']
    response = await kept.kept_on_device_answer(store, stale, works, aliases, **arguments)
    assert json.loads(response.body)['status'] == 'kept_on_device'
    assert ('intakes', 'bp_kept') in store.rows


def test_the_auto_process_setting_routes_are_gone(client):
    http, _ = client
    assert http.get('/v1/users/held-audio-settings').status_code == 404
