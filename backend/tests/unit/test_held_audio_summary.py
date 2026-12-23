import asyncio
from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

import inspect
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from models.users import HeldAudioSummary
from database import processing_backlog as backlog_store
from database import fsr_read_cache
from database.fsr_read_cache import forget_request_reads, request_read_scope
from utils import processing_backlog as backlog, processing_backlog_worker as backlog_worker
from utils.sync import cap_hold, cap_hold_recovery
from utils.sync import held_audio_summary as summary


def test_manifest_records_recording_start():
    body = cap_hold.hold_manifest({'audio_path': 'chunks/u/cap-held/a.wav.enc'}, 12.4, 100.0, 1_700_000_000)
    assert body['started_at'] == 1_700_000_000
    assert body['listed_at'] == 1_700_000_000
    assert body['state'] == 'held'
    assert body['seconds'] == 12.4
    assert cap_hold.hold_started_at({'timestamp': 12.9}) == 12
    assert cap_hold.hold_started_at({'timestamp': True}) is None
    assert cap_hold.hold_started_at({}) is None


def test_flag_off_does_not_read_holds(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')

    def explode(uid):
        raise AssertionError('holds were read while dispatch enforcement is off')

    monkeypatch.setattr(summary, '_load_rows', explode)
    monkeypatch.setattr(summary, '_load_summary', explode)
    monkeypatch.setattr(summary, 'funded_allowance', explode)
    assert summary.client_held_audio('synthetic') is None


def test_exhausted_account_lists_holds_and_asks_the_client_to_retain_live(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    now = datetime(2026, 10, 17, 12, tzinfo=timezone.utc)
    result = summary.client_held_audio(
        'synthetic',
        allowance=SimpleNamespace(managed=False),
        rows=[
            {'id': 'older', 'started_at': 100, 'seconds': 30},
            {'id': 'newer', 'started_at': 200, 'seconds': 90},
            {'id': 'empty', 'started_at': 300, 'seconds': 0},
        ],
        now=now,
    )
    assert isinstance(result, HeldAudioSummary)
    assert result.retain_live is True
    assert result.seconds == 120
    assert result.count == 2
    assert [row.id for row in result.recordings] == ['newer', 'older']
    assert result.reset_at == int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())


def test_funded_account_with_nothing_held_omits_the_field(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    assert summary.client_held_audio('synthetic', allowance=SimpleNamespace(managed=True), rows=[]) is None


def test_funded_account_still_reports_audio_already_held(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    result = summary.client_held_audio(
        'synthetic',
        allowance=SimpleNamespace(managed=True),
        rows=[{'id': 'held', 'started_at': 50, 'seconds': 15}],
        now=datetime(2026, 10, 17, tzinfo=timezone.utc),
    )
    assert result is not None
    assert result.retain_live is False
    assert result.seconds == 15
    assert result.count == 1


def test_summary_total_is_exact_when_the_page_is_truncated(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    result = summary.client_held_audio(
        'synthetic',
        allowance=SimpleNamespace(managed=False),
        summary={'seconds': 9000, 'count': 40},
        rows=[{'id': 'newest', 'started_at': 500, 'seconds': 30}],
        now=datetime(2026, 10, 17, tzinfo=timezone.utc),
    )
    assert result is not None
    assert result.seconds == 9000
    assert result.count == 40
    assert [row.id for row in result.recordings] == ['newest']


def test_positive_count_reads_the_summary_then_one_page(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    reads = {'summary': 0, 'rows': 0}

    def load_summary(uid):
        reads['summary'] += 1
        return {'seconds': 40, 'count': 2}

    def load_rows(uid):
        reads['rows'] += 1
        return [{'id': 'a', 'started_at': 2, 'seconds': 10}, {'id': 'b', 'started_at': 1, 'seconds': 30}]

    def explode(*args, **kwargs):
        raise AssertionError('funded_allowance was resolved again')

    monkeypatch.setattr(summary, '_load_summary', load_summary)
    monkeypatch.setattr(summary, '_load_rows', load_rows)
    monkeypatch.setattr(summary, 'funded_allowance', explode)
    result = summary.client_held_audio('synthetic', allowance=SimpleNamespace(managed=False))
    assert reads == {'summary': 1, 'rows': 1}
    assert result is not None and result.seconds == 40 and result.count == 2


def test_empty_summary_does_not_query_holds(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setattr(summary, '_load_summary', lambda uid: {'seconds': 0, 'count': 0})
    monkeypatch.setattr(summary, '_load_rows', lambda uid: (_ for _ in ()).throw(AssertionError('page was read')))
    assert summary.client_held_audio('synthetic', allowance=SimpleNamespace(managed=True)) is None


def test_plus_anniversary_is_not_the_minute_counter_reset():
    """Legacy Plus billing can end mid-month. The counter still rolls at 00:00 UTC on the 1st."""
    plus = SimpleNamespace(plan='plus', current_period_end=int(datetime(2026, 10, 17, tzinfo=timezone.utc).timestamp()))
    now = datetime(2026, 10, 16, tzinfo=timezone.utc)
    assert summary.plan_reset_at(plus, now) == int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())


def test_subscription_open_never_creates_recovery_intent(monkeypatch):
    choose = Mock(side_effect=AssertionError('subscription read created processing consent'))
    start = Mock(side_effect=AssertionError('subscription read persisted processing intent'))
    run = AsyncMock(side_effect=AssertionError('subscription read started paid work'))
    recover = AsyncMock(side_effect=AssertionError('subscription read started held recovery'))
    monkeypatch.setattr(backlog, 'choose', choose)
    monkeypatch.setattr(backlog_store, 'start', start)
    monkeypatch.setattr(backlog_worker, 'run', run)
    monkeypatch.setattr(cap_hold_recovery, 'recover', recover)
    for managed in (False, True):
        monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
        monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')
        response = SimpleNamespace()
        allowance = SimpleNamespace(managed=managed)
        summary.attach_subscription_held_audio(response, 'synthetic', allowance)
        assert not hasattr(response, 'held_audio') or response.held_audio is None

        monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
        monkeypatch.setattr(summary, '_load_summary', lambda uid: {'seconds': 5, 'count': 1})
        monkeypatch.setattr(summary, '_load_rows', lambda uid: [{'id': 'a', 'started_at': 9, 'seconds': 5}])
        summary.attach_subscription_held_audio(response, 'synthetic', allowance)
        assert response.held_audio.seconds == 5
        for entry in (choose, start, run, recover):
            entry.assert_not_called()


def test_partial_receipts_and_retries_adjust_summary_under_lease(monkeypatch):
    from contextlib import nullcontext
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    key = ('users', 'synthetic', 'stt_cap_holds', 'a')
    total_key = ('users', 'synthetic', 'stt_cap_hold_summary', 'current')
    client = StrictFirestore(
        {
            key: {'state': 'held', 'lease_until': 1000, 'lease_token': 'owner', 'seconds': 80},
            total_key: {'version': 2, 'seconds': 80, 'count': 1},
        }
    )
    monkeypatch.setattr(cap_hold, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(cap_hold, 'external_write_fence', lambda uid: nullcontext())
    monkeypatch.setattr(cap_hold.time, 'time', lambda: 100)
    ref = client.document('/'.join(key))
    # VAD planned only 60s; discarded silence ceases to be waiting.
    assert cap_hold.checkpoint('synthetic', ref, 'owner', {'piece_plan': {'a': {'seconds': 20}, 'b': {'seconds': 40}}})
    assert client.rows[total_key]['seconds'] == 60
    for _ in range(2):
        assert cap_hold.checkpoint('synthetic', ref, 'owner', {'piece_receipts': {'a': {'state': 'transcribed'}}})
        assert client.rows[total_key]['seconds'] == 40
    assert not cap_hold.checkpoint('synthetic', ref, 'stale', {'state': 'completed'})
    assert cap_hold.checkpoint(
        'synthetic',
        ref,
        'owner',
        {
            'piece_receipts': {'a': {'state': 'transcribed'}, 'b': {'state': 'failed_reconciliation'}},
            'failed_reconciliation': True,
            'state': 'completed',
        },
    )
    assert client.rows[total_key] == {'version': 2, 'seconds': 40, 'count': 1}
    assert cap_hold.checkpoint('synthetic', ref, 'owner', {'state': 'retained'})
    assert client.rows[total_key]['seconds'] == 40


def test_fractional_pieces_do_not_accumulate_rounding_drift(monkeypatch):
    assert cap_hold.summary_after({'seconds': 0.4, 'count': 1}, 0.4, 1)['seconds'] == 0.8
    assert cap_hold.remaining_seconds({'state': 'held', 'piece_plan': {}, 'seconds': 80}) == 0


class _HoldQuery:
    def __init__(self, events):
        self.events = events

    def where(self, *args, **kwargs):
        self.events.append('where')
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, count):
        self.events.append(('limit', count))
        return self

    def stream(self):
        self.events.append('stream')
        return []


def _summary_ref(payload):
    return lambda uid: SimpleNamespace(
        get=lambda: SimpleNamespace(exists=True, to_dict=lambda: dict(payload)),
    )


def test_zero_summary_count_issues_no_hold_list_read(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    events = []
    monkeypatch.setattr(summary, 'holds', lambda uid: _HoldQuery(events))
    monkeypatch.setattr(cap_hold, 'summary_ref', _summary_ref({'version': 2, 'seconds': 0, 'count': 0}))
    assert summary.client_held_audio('synthetic', allowance=SimpleNamespace(managed=True)) is None
    retained = summary.client_held_audio('synthetic', allowance=SimpleNamespace(managed=False))
    assert retained is not None and retained.count == 0 and retained.recordings == []
    assert events == []


def test_positive_summary_count_lists_at_most_twenty_holds(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    events = []
    monkeypatch.setattr(summary, 'holds', lambda uid: _HoldQuery(events))
    monkeypatch.setattr(cap_hold, 'summary_ref', _summary_ref({'version': 2, 'seconds': 30, 'count': 2}))
    result = summary.client_held_audio('synthetic', allowance=SimpleNamespace(managed=False))
    assert result is not None and result.count == 2
    assert events == ['where', ('limit', summary.LIST_LIMIT), 'stream']


def test_summary_documents_dedupe_inside_one_request_and_name_their_callers(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"request_read_dedupe":100}')
    callers = []
    gets = {'held': 0, 'deferred': 0}

    class HeldRef:
        def get(self):
            frame = inspect.currentframe().f_back
            callers.append(f"{frame.f_globals['__name__']}:{frame.f_code.co_name}")
            gets['held'] += 1
            return SimpleNamespace(exists=True, to_dict=lambda: {'version': 2, 'seconds': 0, 'count': 0})

    class DeferredRef:
        def get(self):
            frame = inspect.currentframe().f_back
            callers.append(f"{frame.f_globals['__name__']}:{frame.f_code.co_name}")
            gets['deferred'] += 1
            return SimpleNamespace(exists=True, to_dict=lambda: {'count': 0})

    monkeypatch.setattr(cap_hold, 'summary_ref', lambda uid: HeldRef())
    monkeypatch.setattr(backlog_store, 'summary_ref', lambda uid: DeferredRef())

    async def once():
        scope = request_read_scope()
        await anext(scope)
        try:
            assert cap_hold.ensure_summary('synthetic')['count'] == 0
            assert cap_hold.ensure_summary('synthetic')['count'] == 0
            assert backlog_store.read('synthetic') == {'count': 0}
            assert backlog_store.read('synthetic') == {'count': 0}
            forget_request_reads('synthetic')
            assert cap_hold.ensure_summary('synthetic')['count'] == 0
            assert backlog_store.read('synthetic') == {'count': 0}
        finally:
            await scope.aclose()

    asyncio.run(once())
    assert gets == {'held': 2, 'deferred': 2}
    assert callers == [
        'utils.sync.cap_hold:read_held_audio_summary',
        'database.processing_backlog:read_processing_backlog_summary',
        'utils.sync.cap_hold:read_held_audio_summary',
        'database.processing_backlog:read_processing_backlog_summary',
    ]


def test_summary_documents_reread_when_request_dedupe_is_off(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    gets = {'held': 0}

    class HeldRef:
        def get(self):
            gets['held'] += 1
            return SimpleNamespace(exists=True, to_dict=lambda: {'version': 2, 'seconds': 0, 'count': 0})

    monkeypatch.setattr(cap_hold, 'summary_ref', lambda uid: HeldRef())

    async def once():
        scope = request_read_scope()
        await anext(scope)
        try:
            cap_hold.ensure_summary('synthetic')
            cap_hold.ensure_summary('synthetic')
        finally:
            await scope.aclose()

    asyncio.run(once())
    assert gets['held'] == 2


def test_summary_memo_is_dropped_only_after_the_staged_write_commits(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"request_read_dedupe":100}')
    gets = {'n': 0}
    order = []

    class SummaryRef:
        def get(self):
            gets['n'] += 1
            return SimpleNamespace(exists=True, to_dict=lambda: {'count': 1, 'seconds': 1, 'units': 1})

    class ItemRef:
        def get(self, transaction=None):
            return SimpleNamespace(to_dict=lambda: {'seconds': 1, 'units': 1, 'queued_at': 1, 'started_at': 0})

    class Items:
        def document(self, identity):
            return ItemRef()

    class Tx:
        def set(self, *args, **kwargs):
            return None

        def delete(self, *args, **kwargs):
            return None

    class Fence:
        def __enter__(self):
            return None

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(backlog_store, 'summary_ref', lambda uid, firestore_client=None: SummaryRef())
    monkeypatch.setattr(backlog_store, 'items', lambda uid, firestore_client=None: Items())

    def tracking_forget(uid):
        order.append('forget')
        forget_request_reads(uid)

    monkeypatch.setattr(fsr_read_cache, 'forget_request_reads', tracking_forget)

    async def once():
        scope = request_read_scope()
        await anext(scope)
        try:
            assert backlog_store.read('synthetic')['count'] == 1
            staged = backlog_store.stage_transition(
                Tx(),
                'synthetic',
                'text',
                {},
                {'processing_deferred': False},
                firestore_client=object(),
            )
            assert staged is True
            assert order == []
            assert backlog_store.read('synthetic')['count'] == 1
            assert gets['n'] == 1

            def fake_transactional(fn):
                def wrapped(tx):
                    order.append('begin')
                    result = fn(tx)
                    order.append('end')
                    return result

                return wrapped

            monkeypatch.setattr(backlog_store.firestore, 'transactional', fake_transactional)
            monkeypatch.setattr(
                backlog_store, 'get_firestore_client', lambda: SimpleNamespace(transaction=lambda: Tx())
            )
            monkeypatch.setattr(backlog_store, 'external_write_fence', lambda uid, *, firestore_client: Fence())
            backlog_store.remove('synthetic', 'text')
            assert order == ['begin', 'end', 'forget']
            assert backlog_store.read('synthetic')['count'] == 1
            assert gets['n'] == 2
        finally:
            await scope.aclose()

    asyncio.run(once())


def test_held_summary_is_present_with_legacy_dispatch_alone(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')
    result = summary.client_held_audio(
        'synthetic', allowance=SimpleNamespace(managed=False), rows=[{'id': 'held', 'started_at': 100, 'seconds': 60}]
    )
    assert result.seconds == 60 and result.retain_live is True


# --- allowance-held batch audio in the same summary -------------------------------------------


def _exhausted():
    return SimpleNamespace(managed=False, reason='plan_allowance_exhausted')


def _batch_cache(monkeypatch, cached=None):
    stored = {}
    monkeypatch.setattr(summary.redis_db, 'get_generic_cache', lambda key: cached)
    monkeypatch.setattr(
        summary.redis_db, 'set_generic_cache', lambda key, value, ttl: stored.update({key: (value, ttl)})
    )
    return stored


def test_batch_units_group_into_exact_non_overlapping_stretches_without_extrapolation():
    hour = 3600.0
    units = [
        {'segment_id': 'a', 'capture_at': 10 * hour + 1200, 'duration_seconds': 30.0},
        {'segment_id': 'b', 'capture_at': 10 * hour + 0.9, 'duration_seconds': 30.0},
        {'segment_id': 'c', 'capture_at': 13 * hour, 'duration_seconds': 20.4},
        {'segment_id': 'd', 'capture_at': 0, 'duration_seconds': 20.0},
        {'segment_id': 'e', 'capture_at': 400.0, 'duration_seconds': True},
    ]
    # Even when held_count is larger than the provided list, batch_held_totals never extrapolates.
    totals = summary.batch_held_totals(units, held_count=6)
    assert totals['seconds'] == 80
    assert totals['count'] == 2
    assert totals['recordings'] == [
        {'id': 'held-46800', 'started_at': 46800, 'seconds': 20},
        {'id': 'held-36000', 'started_at': 36000, 'seconds': 60},
    ]


def test_batch_held_totals_merges_overlaps_and_splits_at_true_30m_gap():
    # Identical / overlapping chunks (live + sync overlap) must not double-count.
    overlapping = [
        {'capture_at': 1000.0, 'duration_seconds': 30.0},
        {'capture_at': 1000.0, 'duration_seconds': 30.0},
        {'capture_at': 1015.0, 'duration_seconds': 30.0},
    ]
    deduped = summary.batch_held_totals(overlapping)
    assert deduped == {
        'seconds': 45,
        'count': 1,
        'recordings': [{'id': 'held-1000', 'started_at': 1000, 'seconds': 45}],
    }

    # Distinct stretches separated by >30 min stay distinct (no widened 4h gap collapse).
    stretches = [
        {'capture_at': 10_000.0, 'duration_seconds': 60.0},
        {'capture_at': 10_000.0 + 2400.0, 'duration_seconds': 24.0},
        {'capture_at': 10_000.0 + 6000.0, 'duration_seconds': 13.0},
        {'capture_at': 10_000.0 + 7900.0, 'duration_seconds': 120.0},
    ]
    grouped = summary.batch_held_totals(stretches)
    assert grouped['count'] == 4
    assert grouped['seconds'] == 60 + 24 + 13 + 120
    assert [row['seconds'] for row in grouped['recordings']] == [120, 13, 24, 60]
    assert summary.batch_held_totals([]) == {'seconds': 0, 'count': 0, 'recordings': []}


def test_batch_held_audio_is_read_only_at_the_plan_limit(monkeypatch):
    _batch_cache(monkeypatch)
    monkeypatch.setattr(summary, '_read_batch_held', lambda uid: (_ for _ in ()).throw(AssertionError('read')))
    for allowance in (
        SimpleNamespace(managed=True, reason='plan_within_allowance'),
        SimpleNamespace(managed=True, reason='support_credit'),
        SimpleNamespace(managed=False, reason='allowance_unavailable'),
        SimpleNamespace(managed=False, reason='subscription_inactive'),
    ):
        assert summary.batch_held_audio('synthetic', allowance) is None
        response = SimpleNamespace(held_audio=None)
        asyncio.run(summary.attach_batch_held_audio_async(response, 'synthetic', allowance))
        assert response.held_audio is None
    monkeypatch.setenv(summary.BATCH_HELD_SWITCH, 'off')
    assert summary.batch_held_audio('synthetic', _exhausted()) is None
    response = SimpleNamespace(held_audio=None)
    asyncio.run(summary.attach_batch_held_audio_async(response, 'synthetic', _exhausted()))
    assert response.held_audio is None


def test_batch_held_audio_cold_cache_enforces_deadline_inside_sync_worker_and_fences_lease(monkeypatch):
    import hashlib
    import json
    import threading

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(summary, 'BATCH_HELD_PAGE_LIMIT', 2)
    # Deterministic monotonic clock: page 1 advances it past max_wait_seconds so worker-thread
    # startup jitter under CI load cannot skip page 1 and trip an unrelated empty-page assertion.
    clock = {'now': 1000.0}
    monkeypatch.setattr(summary, 'time', SimpleNamespace(monotonic=lambda: clock['now']))

    # Atomic in-memory Redis fake backing get_generic_cache, SET NX EX, and Lua compare+set+del.
    kv: dict[str, str] = {}
    ttls: dict[str, int] = {}
    eval_calls: list[tuple[str, int, tuple[str, ...]]] = []
    worker_threads: list[int] = []
    main_thread = threading.get_ident()
    on_before_publish: list = []

    class FakeAtomicRedis:
        def get(self, key: str):
            return kv.get(key)

        def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None):
            worker_threads.append(threading.get_ident())
            if nx and key in kv:
                return False
            kv[key] = value
            if ex is not None:
                ttls[key] = ex
            return True

        def eval(self, script: str, numkeys: int, *args: str):
            eval_calls.append((script, numkeys, args))
            assert script == summary._PUBLISH_IF_OWNED_LUA and numkeys == 2
            lease_key, cache_key, token, payload, ttl_str = args
            if on_before_publish:
                on_before_publish.pop(0)()
            if kv.get(lease_key) == token:
                kv[cache_key] = payload
                ttls[cache_key] = int(ttl_str)
                kv.pop(lease_key, None)
                return 1
            return 0

    fake_redis = FakeAtomicRedis()
    monkeypatch.setattr(summary.redis_db, 'request_deadline_redis_client', lambda: fake_redis)

    # 1. Slow synchronous read: page 1 advances the fake clock past max_wait_seconds. The real
    # wait_for budget stays generous so worker-thread dispatch latency cannot cancel the task.
    # The worker must NOT issue page 2 after the shared deadline passes and must publish nothing.
    recorded = []
    monkeypatch.setattr(summary, 'record_fallback', lambda **labels: recorded.append(labels))
    page_calls: list[tuple[int, float]] = []
    worker_done = threading.Event()
    orig_load = summary._load_or_refresh_batch_held_audio

    def tracked_load(uid, deadline_mono):
        try:
            return orig_load(uid, deadline_mono)
        finally:
            worker_done.set()

    monkeypatch.setattr(summary, '_load_or_refresh_batch_held_audio', tracked_load)
    monkeypatch.setattr(summary.batch_view, 'read_held_unit_count', lambda store, owner_key, *, timeout: 4)

    def slow_sync_page(store, owner_key, *, limit, timeout, after=None):
        page_calls.append((len(page_calls) + 1, timeout))
        clock['now'] += 1.01
        return [
            {'segment_id': 's1', 'capture_at': 100.0, 'duration_seconds': 30.0},
            {'segment_id': 's2', 'capture_at': 130.0, 'duration_seconds': 30.0},
        ]

    monkeypatch.setattr(summary.batch_view, 'read_held_units', slow_sync_page)

    first_response = SimpleNamespace(held_audio=None)
    asyncio.run(summary.attach_batch_held_audio_async(first_response, 'synthetic', _exhausted(), max_wait_seconds=1.0))
    assert worker_done.wait(timeout=5.0)
    assert first_response.held_audio is None
    assert len(page_calls) == 1  # Deadline checked before page 2: never issued another page.
    assert page_calls[0][1] <= 1.0  # RPC timeout clamped to remaining total budget.
    assert worker_threads and all(tid != main_thread for tid in worker_threads)  # Redis/claim off event loop.
    assert summary._summary_redis_key('synthetic') not in kv
    assert recorded and recorded[-1]['reason'] == 'timeout'

    # 2. Ownership changing right at publication: atomic Lua rejects stale publish AND preserves
    # both the newer owner's lease and newer cached totals (no TOCTOU window).
    lease_key = summary._lease_key('synthetic')
    cache_key = summary._summary_redis_key('synthetic')
    kv[lease_key] = 'token-stale'
    newer_totals = {'seconds': 99, 'count': 1, 'recordings': [{'id': 'held-900', 'started_at': 900, 'seconds': 99}]}

    def supersede_at_publish():
        kv[lease_key] = 'token-newer'
        kv[cache_key] = json.dumps(newer_totals)
        ttls[cache_key] = summary.BATCH_HELD_CACHE_SECONDS

    on_before_publish.append(supersede_at_publish)
    monkeypatch.setattr(
        summary,
        '_read_batch_held',
        lambda uid, **kwargs: {
            'seconds': 10,
            'count': 1,
            'recordings': [{'id': 'held-1', 'started_at': 1, 'seconds': 10}],
        },
    )
    stale_result = summary._refresh_batch_held_audio(
        'synthetic', deadline_mono=clock['now'] + 5.0, lease_token='token-stale'
    )
    assert stale_result is None
    assert kv[lease_key] == 'token-newer'
    assert summary.redis_db.get_generic_cache('batch_held_audio_summary:synthetic') == newer_totals

    # 3. After lease expiry, a fresh cold request recovers cleanly, atomically publishes exact
    # serialized totals + TTL and releases its lease in one Redis eval, then serves from Redis.
    kv.clear()
    ttls.clear()
    eval_calls.clear()
    monkeypatch.setattr(summary, '_load_or_refresh_batch_held_audio', orig_load)
    monkeypatch.setattr(summary, '_read_batch_held', summary._read_batch_held)
    monkeypatch.undo()
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(summary, 'BATCH_HELD_PAGE_LIMIT', 2)
    monkeypatch.setattr(summary.redis_db, 'request_deadline_redis_client', lambda: fake_redis)
    pages_called = []

    def count(store, owner_key, *, timeout):
        assert store.namespace == 'batch_pipeline_prod'
        assert owner_key == hashlib.sha256(b'synthetic').hexdigest()
        return 3

    def page_reader(store, owner_key, *, limit, timeout, after=None):
        pages_called.append((owner_key, limit, after))
        if after is None:
            return [
                {'segment_id': 's1', 'capture_at': 100.0, 'duration_seconds': 30.0},
                {'segment_id': 's2', 'capture_at': 115.0, 'duration_seconds': 30.0},
            ]
        return [
            {'segment_id': 's3', 'capture_at': 5000.0, 'duration_seconds': 25.0},
        ]

    monkeypatch.setattr(summary.batch_view, 'read_held_unit_count', count)
    monkeypatch.setattr(summary.batch_view, 'read_held_units', page_reader)
    recovered = SimpleNamespace(held_audio=None)
    asyncio.run(summary.attach_batch_held_audio_async(recovered, 'synthetic', _exhausted()))
    expected_totals = {
        'seconds': 70,
        'count': 2,
        'recordings': [
            {'id': 'held-5000', 'started_at': 5000, 'seconds': 25},
            {'id': 'held-100', 'started_at': 100, 'seconds': 45},
        ],
    }
    assert recovered.held_audio is not None
    assert (recovered.held_audio.seconds, recovered.held_audio.count) == (70, 2)
    expected_key = hashlib.sha256(b'synthetic').hexdigest()
    assert pages_called == [(expected_key, 2, None), (expected_key, 2, (115.0, 's2'))]
    assert len(eval_calls) == 1  # One atomic compare+publish+release Redis eval.
    assert lease_key not in kv
    assert ttls[cache_key] == summary.BATCH_HELD_CACHE_SECONDS
    assert summary.redis_db.get_generic_cache('batch_held_audio_summary:synthetic') == expected_totals

    # Subsequent read hits Redis directly without touching Firestore.
    monkeypatch.setattr(
        summary, '_read_batch_held', lambda uid, **kwargs: (_ for _ in ()).throw(AssertionError('read'))
    )
    assert summary.batch_held_audio('synthetic', _exhausted()) == expected_totals


def test_batch_held_audio_async_records_timeout_when_worker_exceeds_wait_budget(monkeypatch):
    import threading

    started = threading.Event()
    recorded = []
    monkeypatch.setattr(summary, 'record_fallback', lambda **labels: recorded.append(labels))

    async def never_finishes(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(summary, 'run_blocking', never_finishes)
    response = SimpleNamespace(held_audio=None)
    asyncio.run(summary.attach_batch_held_audio_async(response, 'synthetic', _exhausted(), max_wait_seconds=0.05))
    assert started.is_set()
    assert response.held_audio is None
    assert recorded and recorded[-1]['reason'] == 'timeout'


def test_batch_held_audio_without_parked_units_skips_the_unit_page(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    stored = _batch_cache(monkeypatch)
    monkeypatch.setattr(summary.batch_view, 'read_held_unit_count', lambda store, owner_key, *, timeout: 0)
    monkeypatch.setattr(summary.batch_view, 'read_held_units', lambda *args, **kwargs: _no_unit_page())
    totals = summary._refresh_batch_held_audio('synthetic')
    assert totals == {'seconds': 0, 'count': 0, 'recordings': []}
    assert stored == {'batch_held_audio_summary:synthetic': (totals, summary.BATCH_HELD_CACHE_SECONDS)}
    _batch_cache(monkeypatch, cached=totals)
    assert summary.batch_held_audio('synthetic', _exhausted()) is None


def test_batch_held_audio_omits_and_does_not_cache_above_cap(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    stored = _batch_cache(monkeypatch)
    recorded = []
    monkeypatch.setattr(summary, 'record_fallback', lambda **labels: recorded.append(labels))
    monkeypatch.setattr(summary, 'BATCH_HELD_PAGE_LIMIT', 2)
    monkeypatch.setattr(summary, 'BATCH_HELD_MAX_PAGES', 2)

    # Case 1: held_count exceeds cap (4) — skips unit page reads entirely and publishes nothing.
    monkeypatch.setattr(summary.batch_view, 'read_held_unit_count', lambda store, owner_key, *, timeout: 5)
    monkeypatch.setattr(summary.batch_view, 'read_held_units', lambda *args, **kwargs: _no_unit_page())
    assert summary._refresh_batch_held_audio('synthetic') is None
    assert stored == {}
    assert recorded and recorded[-1]['reason'] == 'quota'

    # Case 2: held_count looks within cap (stale), but pagination fills all max pages without
    # proving exhaustion — must omit and never cache partial totals.
    recorded.clear()
    monkeypatch.setattr(summary.batch_view, 'read_held_unit_count', lambda store, owner_key, *, timeout: 4)
    pages = [
        [
            {'segment_id': 's1', 'capture_at': 100.0, 'duration_seconds': 30.0},
            {'segment_id': 's2', 'capture_at': 130.0, 'duration_seconds': 30.0},
        ],
        [
            {'segment_id': 's3', 'capture_at': 160.0, 'duration_seconds': 30.0},
            {'segment_id': 's4', 'capture_at': 190.0, 'duration_seconds': 30.0},
        ],
    ]
    calls = {'n': 0}

    def full_pages(store, owner_key, *, limit, timeout, after=None):
        idx = calls['n']
        calls['n'] += 1
        return pages[idx]

    monkeypatch.setattr(summary.batch_view, 'read_held_units', full_pages)
    assert summary._refresh_batch_held_audio('synthetic') is None
    assert calls['n'] == 2
    assert stored == {}
    assert recorded and recorded[-1]['reason'] == 'quota'


def test_batch_held_audio_omits_and_does_not_cache_on_invalid_or_stalled_cursor(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    stored = _batch_cache(monkeypatch)
    recorded = []
    monkeypatch.setattr(summary, 'record_fallback', lambda **labels: recorded.append(labels))
    monkeypatch.setattr(summary, 'BATCH_HELD_PAGE_LIMIT', 2)
    monkeypatch.setattr(summary, 'BATCH_HELD_MAX_PAGES', 5)
    monkeypatch.setattr(summary.batch_view, 'read_held_unit_count', lambda store, owner_key, *, timeout: 4)

    # Case 1: full page whose last row lacks a valid segment_id cursor.
    monkeypatch.setattr(
        summary.batch_view,
        'read_held_units',
        lambda store, owner_key, *, limit, timeout, after=None: [
            {'segment_id': 's1', 'capture_at': 100.0, 'duration_seconds': 30.0},
            {'segment_id': '', 'capture_at': 130.0, 'duration_seconds': 30.0},
        ],
    )
    assert summary._refresh_batch_held_audio('synthetic') is None
    assert stored == {}
    assert recorded and recorded[-1]['reason'] == 'malformed'

    # Case 2: stalled cursor (second page repeats the same cursor as the first page).
    recorded.clear()
    monkeypatch.setattr(
        summary.batch_view,
        'read_held_units',
        lambda store, owner_key, *, limit, timeout, after=None: [
            {'segment_id': 's1', 'capture_at': 100.0, 'duration_seconds': 30.0},
            {'segment_id': 's2', 'capture_at': 130.0, 'duration_seconds': 30.0},
        ],
    )
    assert summary._refresh_batch_held_audio('synthetic') is None
    assert stored == {}
    assert recorded and recorded[-1]['reason'] == 'malformed'


def _no_unit_page():
    raise AssertionError('unit page read')


def test_batch_held_audio_read_failure_omits_the_row(monkeypatch):
    from google.api_core.exceptions import DeadlineExceeded

    stored = _batch_cache(monkeypatch)
    recorded = []
    monkeypatch.setattr(summary, 'record_fallback', lambda **labels: recorded.append(labels))

    def fail(uid):
        raise DeadlineExceeded('slow')

    monkeypatch.setattr(summary, '_read_batch_held', fail)
    assert summary._refresh_batch_held_audio('synthetic') is None
    assert stored == {}
    assert recorded and recorded[0]['from_mode'] == 'batch_held_audio_summary'
    assert recorded[0]['reason'] == 'timeout'


def test_batch_held_audio_slow_lookup_under_active_billing_budget_degrades_without_503(monkeypatch):
    import time
    from google.api_core.exceptions import DeadlineExceeded
    from database.firestore_read_scope import budget_firestore_rpc, request_read_budget
    from utils.billing_reads import run_billing_read
    from utils.other.list_budget import ListReadBudget

    stored = _batch_cache(monkeypatch)
    recorded = []
    monkeypatch.setattr(summary, 'record_fallback', lambda **labels: recorded.append(labels))
    monkeypatch.setattr(summary, '_claim_batch_held_refresh', lambda uid, tok: True)

    def slow_get(self, timeout=None, retry=None):
        raise DeadlineExceeded('slow batch lookup')

    scoped_get = budget_firestore_rpc(slow_get)

    def slow_read(uid, *, deadline_mono=None):
        # _refresh_batch_held_audio detaches request_read_budget so DeadlineExceeded never
        # poisons the parent user_subscription budget into a 503.
        scoped_get(object(), timeout=summary.BATCH_HELD_READ_SECONDS)
        return {'seconds': 0, 'count': 0, 'recordings': []}

    monkeypatch.setattr(summary, '_read_batch_held', slow_read)

    now_mono = time.monotonic()
    parent_budget = ListReadBudget(
        deadline_monotonic=now_mono + 24.0,
        started_monotonic=now_mono,
        route='user_subscription',
        strict_documents=True,
    )

    async def call_subscription_read():
        response = SimpleNamespace(held_audio=None)
        await summary.attach_batch_held_audio_async(
            response, 'synthetic', _exhausted(), max_wait_seconds=parent_budget.remaining_seconds
        )
        return response

    response = asyncio.run(run_billing_read(parent_budget, call_subscription_read))
    assert response.held_audio is None
    assert parent_budget.truncated is False
    assert parent_budget.exhaustion_reason is None
    assert request_read_budget.get() is None
    assert stored == {}
    assert recorded and recorded[0]['from_mode'] == 'batch_held_audio_summary'
    assert recorded[0]['to_mode'] == 'omitted'
    assert recorded[0]['reason'] == 'timeout'
    assert recorded[0]['outcome'] == 'degraded'


def test_attach_batch_held_audio_creates_or_extends_the_summary(monkeypatch):
    totals = {'seconds': 120, 'count': 3, 'recordings': [{'id': 'a', 'started_at': 500, 'seconds': 60}]}
    monkeypatch.setattr(summary, 'batch_held_audio', lambda uid, allowance: totals)
    monkeypatch.setattr(summary, 'plan_reset_at', lambda subscription: 1_800_000_000)
    response = SimpleNamespace(held_audio=None)
    summary.attach_batch_held_audio(response, 'synthetic', _exhausted())
    held = response.held_audio
    assert (held.seconds, held.count, held.retain_live, held.state) == (120, 3, False, 'paused')
    assert held.reset_at == 1_800_000_000
    assert [row.id for row in held.recordings] == ['a']

    response = SimpleNamespace(
        held_audio=HeldAudioSummary(
            seconds=30,
            reset_at=7,
            retain_live=True,
            count=1,
            recordings=[{'id': 'sync', 'started_at': 900, 'seconds': 30}],
        )
    )
    summary.attach_batch_held_audio(response, 'synthetic', _exhausted())
    held = response.held_audio
    assert (held.seconds, held.count, held.retain_live, held.reset_at) == (150, 4, True, 7)
    assert [row.id for row in held.recordings] == ['sync', 'a']

    monkeypatch.setattr(summary, 'batch_held_audio', lambda uid, allowance: None)
    response = SimpleNamespace(held_audio=None)
    summary.attach_batch_held_audio(response, 'synthetic', _exhausted())
    assert response.held_audio is None
