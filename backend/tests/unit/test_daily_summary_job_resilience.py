"""Survivability contract for the daily-summary notifications job (#12530).

The job is a time-limited Cloud Run Job serving tens of thousands
of users. Before this contract, an execution that ran out of wall clock was
killed mid-batch and the next execution restarted at the head, so the users
after the kill point were never reached on any run and produced no error of
their own. These tests execute the real job functions through the module's own
seams (fake Redis, injected clock, injected per-user worker).
"""

import asyncio
import functools
import json
import logging
import re
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Dict, Iterator, List, Tuple

import pytest
import yaml

from tests.unit.fixtures.work_contracts import assert_resume
from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

# Imported for its side effect on import cost, not for its API: the job imports
# learned_today lazily, so without this the pydantic model build inside
# models.daily_summary_payload lands in the call phase of the test below and
# trips the fast-unit CPU duration guard. Paying it at collection keeps the
# guard measuring the test rather than a one-time import.
import utils.memory.learned_today  # noqa: F401

# Loaded once here: a fresh recap_window would otherwise load the Firestore SDK a second time.
import utils.action_item_visibility  # noqa: F401

# Cases whose assertions are the legacy batch barrier's own timing or turn order.
_LEGACY_ENGINE_ONLY = {
    'test_blocked_recipient_and_interrupted_page',
    'test_repeated_deadlines_preserve_turns_and_do_not_wrap_or_rewind',
}


@pytest.fixture(autouse=True, params=['legacy', 'paged'])
def _recipient_engine(request, monkeypatch):
    # Every cohort contract below holds on both recipient engines (SCA-6618 kill switch).
    if request.param == 'paged' and request.function.__name__ in _LEGACY_ENGINE_ONLY:
        pytest.skip('asserts the legacy batch barrier; the paged engine has its own test')
    monkeypatch.setenv('DAILY_SUMMARY_PAGED_COHORTS_ENABLED', 'true' if request.param == 'paged' else 'false')


BACKEND_DIR = Path(__file__).resolve().parents[2]


def _module(name: str, **attributes: Any) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


class FakeRedis:
    """Minimal Redis surface used by the job cursor."""

    def __init__(self) -> None:
        self.store: Dict[str, Any] = {}
        self.fail = False

    def get(self, key: str) -> Any:
        if self.fail:
            raise RuntimeError('redis down')
        return self.store.get(key)

    def set(self, key: str, value: Any, ex: Any = None) -> None:
        if self.fail:
            raise RuntimeError('redis down')
        self.store[key] = value

    def delete(self, key: str) -> None:
        if self.fail:
            raise RuntimeError('redis down')
        self.store.pop(key, None)


class FakeClock:
    """Deterministic replacement for ``time.monotonic`` inside the job."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class RecordedFallbacks:
    def __init__(self) -> None:
        self.events: List[Dict[str, str]] = []

    def __call__(self, **kwargs: Any) -> None:
        self.events.append({k: str(v) for k, v in kwargs.items() if k != 'log'})

    def reasons(self) -> List[str]:
        return [event['reason'] for event in self.events]


def _stub_recap_inputs(module) -> None:
    """Input selection is covered by test_recap_window; these cases stub the conversation read."""
    real = module.recap_window

    def inputs(uid, date_str, start, now):
        read = module.conversations_db.get_conversations
        return start, read(uid, start_date=start, end_date=now, date_field='started_at')

    module.recap_window = SimpleNamespace(
        uncovered_inputs=inputs, window_fields=real.window_fields, COVERAGE_BASIS=real.COVERAGE_BASIS
    )


@contextmanager
def _loaded_job() -> Iterator[Tuple[ModuleType, ModuleType, FakeRedis, RecordedFallbacks]]:
    async def no_async_work(*_args: Any, **_kwargs: Any) -> None:
        return None

    def no_db_work(*_args: Any, **_kwargs: Any) -> List[Any]:
        return []

    fake_redis = FakeRedis()
    fallbacks = RecordedFallbacks()
    notification_db = _module(
        'database.notifications',
        get_users_for_daily_summary_indexed=no_db_work,
        get_users_token_in_timezones=no_db_work,
    )

    # The paged engine reads through the same per-test selector: uid order from the frontier.
    def read_page(zones, hour, start, limit):
        rows = sorted(notification_db.get_users_for_daily_summary_indexed(zones, hour), key=lambda r: str(r[0]))
        rows = [row for row in rows if not start or str(row[0]) >= start]
        return rows[:limit], (str(rows[limit][0]) if len(rows) > limit else None)

    def read_by_uid(uids, zones, hour):
        return [row for row in notification_db.get_users_for_daily_summary_indexed(zones, hour) if str(row[0]) in uids]

    notification_db.get_daily_summary_recipients_page = read_page
    notification_db.get_daily_summary_recipients_by_uid = read_by_uid
    notification_message = type(
        'NotificationMessage',
        (),
        {
            '__init__': lambda self, **kwargs: self.__dict__.update(kwargs),
            'get_message_as_dict': staticmethod(lambda message: dict(message.__dict__)),
        },
    )
    stubs = {
        'database.account_deletion_marker': _module(
            'database.account_deletion_marker',
            account_deletion_blocks_user_work=lambda _uid: False,
        ),
        # utils.memory.learned_today -> models.memories -> database._client pulls
        # the Firestore SDK into the import graph; the job never touches it here.
        'database._client': AutoMockModule('database._client'),
        'database.conversations': _module('database.conversations', get_conversations=lambda *_a, **_k: []),
        'database.notifications': notification_db,
        'database.redis_db': _module(
            'database.redis_db',
            try_acquire_daily_summary_lock=lambda *_args: True,
            # Declines before the LLM call hand the day back instead of sitting on the 2h key.
            release_daily_summary_lock=lambda *_args: None,
            try_acquire_notifications_job_run_lock=lambda *_args, **_kwargs: True,
            release_notifications_job_run_lock=lambda *_args, **_kwargs: None,
            r=fake_redis,
        ),
        'models.notification_message': _module(
            'models.notification_message',
            NotificationMessage=notification_message,
        ),
        'utils.conversations.recap_cards': _module(
            'utils.conversations.recap_cards', app_cards=lambda _uid, rows: rows, whole_ids=None
        ),
        'utils.conversations.factory': _module(
            'utils.conversations.factory',
            deserialize_conversation=lambda v: v,
            deserialize_conversations=lambda items: list(items),
        ),
        'utils.llm.external_integrations': _module(
            'utils.llm.external_integrations',
            generate_comprehensive_daily_summary=lambda *_a, **_k: {},
        ),
        'utils.notifications': _module(
            'utils.notifications',
            send_bulk_notification=no_async_work,
            send_notification_detailed=lambda *_a, **_k: (["tok1"], [], []),
        ),
        'utils.observability.fallback': _module('utils.observability.fallback', record_fallback=fallbacks),
        'utils.webhooks': _module('utils.webhooks', day_summary_webhook=no_async_work),
        # The first-week silence pass reads its experiment rule there; the real module loads the Firestore SDK.
        'utils.omi_flags': _module('utils.omi_flags', resolve=lambda *_a: None, rollout_hash=lambda *_a: 0.0),
        'utils.mass_sends': _module('utils.mass_sends', skips=lambda: lambda _uid: False),
        'database.daily_summaries': _module(
            'database.daily_summaries',
            get_daily_summary_by_date=lambda *_args: None,
            create_daily_summary_if_absent=lambda uid, data: ('summary-id', True, data),
            mark_daily_summary_delivery_completed=lambda *_args: None,
        ),
    }

    with stub_modules(stubs):
        notifications = load_module_fresh(
            'utils.other.notifications',
            str(BACKEND_DIR / 'utils' / 'other' / 'notifications.py'),
        )
        _stub_recap_inputs(notifications)
        yield notifications, notification_db, fake_redis, fallbacks


def _users(count: int, hour: int = 22) -> List[Tuple[str, List[str], str]]:
    return [(f'uid-{i:02d}', [f'token-{i:02d}'], 'UTC') for i in range(count)]


# --------------------------------------------------------------- per-user isolation


def test_one_failing_user_does_not_abort_the_rest_of_the_group() -> None:
    with _loaded_job() as (notifications, _db, _redis, _fallbacks):
        served: List[str] = []

        def worker(user: Tuple[Any, ...]) -> None:
            served.append(user[0])
            if user[0] == 'uid-02':
                raise RuntimeError('Error code: 400 - context_length_exceeded')

        notifications._send_summary_notification = worker
        stats = notifications.DailySummaryJobStats()

        finished = asyncio.run(notifications._send_bulk_summary_notification(_users(20), stats=stats, target_hour=22))

        assert finished is True
        assert len(served) == 20, 'every user in the group must still be attempted'
        assert stats.attempted == 20
        assert stats.failed == 1
        assert stats.succeeded == 19


def test_per_user_budget_exceeded_is_recorded_and_skipped() -> None:
    with _loaded_job() as (notifications, _db, _redis, fallbacks):
        # The three fast accounts must finish inside this real budget on a loaded runner; 50ms raced them.
        notifications.DAILY_SUMMARY_USER_BUDGET_SECONDS = 0.5
        release = threading.Event()
        served: List[str] = []

        def worker(user: Tuple[Any, ...]) -> None:
            served.append(user[0])
            if user[0] == 'uid-01':
                assert release.wait(timeout=5)

        notifications._send_summary_notification = worker
        stats = notifications.DailySummaryJobStats()
        try:
            finished = asyncio.run(
                notifications._send_bulk_summary_notification(_users(4), stats=stats, target_hour=22)
            )
        finally:
            release.set()

        assert finished is True
        assert stats.timed_out == 1
        assert stats.succeeded == 3, 'the slow account must not cost its batch-mates their summary'
        assert 'timeout' in fallbacks.reasons()


def test_failing_hour_group_does_not_abort_the_remaining_groups() -> None:
    with _loaded_job() as (notifications, notification_db, _redis, _fallbacks):
        notifications._get_timezones_grouped_by_hour = lambda *_args: {21: ['UTC'], 22: ['Etc/GMT+1']}
        served: List[str] = []

        def read_users(timezones: List[str], target_hour: int) -> List[Any]:
            if target_hour == 21:
                raise RuntimeError('firestore unavailable')
            return _users(3, hour=22)

        notification_db.get_users_for_daily_summary_indexed = read_users
        notifications._send_summary_notification = lambda user: served.append(user[0])

        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert outcome.ok is False
        assert 'firestore unavailable' in (outcome.error_text or '')
        assert served == ['uid-00', 'uid-01', 'uid-02'], 'hour 22 must still be served after hour 21 failed'


# ------------------------------------------------------------------ job budget


def _schedule(notifications):
    return notifications.summary_budget.read_job_cursor(notifications.summary_budget.job_cursor_key())


def _fixed_clock(notifications, now):
    clock = {'now': now}

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            at = clock['now']
            return at.astimezone(tz) if tz else at.replace(tzinfo=None)

    notifications.datetime = FixedDateTime
    return clock


@pytest.mark.parametrize('blocked, budget, cursor', [('uid-00', 20, 8), ('uid-01', 100, 16)])
def test_blocked_recipient_and_interrupted_page(blocked, budget, cursor):
    # The barrier fixes batch membership, but workers can finish in any order.
    with _loaded_job() as (n, db, _redis, fallbacks):
        _fixed_clock(n, datetime(2026, 10, 3, 22, 0, tzinfo=timezone.utc))
        clock = FakeClock()
        n.monotonic = clock
        n.DAILY_SUMMARY_JOB_BUDGET_SECONDS = budget
        n._get_timezones_grouped_by_hour = lambda at: {22: ['UTC'], 23: ['Later']}
        db.get_users_for_daily_summary_indexed = lambda zones, hour: _users(17) if hour == 22 else []
        served, retries = [], []

        def worker(user):
            uid = user[0]
            if user[5]:
                retries.append(uid)
                return
            served.append(uid)
            clock.advance(10)
            if uid == blocked:
                raise n.DailySummaryDeliveryError('unavailable')

        n._send_summary_notification = worker
        assert not asyncio.run(n.send_daily_summary_notification()).complete
        assert len(served) == cursor and not retries
        parts = _schedule(n)['cohorts'][0]['parts']
        assert [(p['hour'], p['uid']) for p in parts] == [(22, f'uid-{cursor:02d}'), (23, '')]
        assert parts[0]['retry_recipients'] == {blocked: True}
        assert 'timeout' in fallbacks.reasons()

        n.DAILY_SUMMARY_JOB_BUDGET_SECONDS = 300
        assert asyncio.run(n.send_daily_summary_notification()).complete
        assert_resume([row[0] for row in _users(17)], sorted(served[:cursor]), sorted(served[cursor:]))
        assert len(served) == 17 and retries == [blocked]
        assert _schedule(n)['cohorts'] == []


def test_repeated_deadlines_preserve_turns_and_do_not_wrap_or_rewind():
    with _loaded_job() as (n, db, _redis, _fallbacks):
        start = datetime(2026, 10, 3, 22, 45, tzinfo=timezone.utc)
        wall = _fixed_clock(n, start)
        clock = FakeClock()
        n.monotonic = clock
        n.DAILY_SUMMARY_JOB_BUDGET_SECONDS = 1
        n._get_timezones_grouped_by_hour = lambda at: {at.hour: ['UTC']}
        calls = []
        reads = []

        def select(zones, hour):
            reads.append(hour)
            if hour == 23 and reads.count(hour) == 1:
                raise RuntimeError('unavailable')
            if hour == 22:
                # The next unserved UID vanishes between ticks.
                return [row for row in _users(26) if row[0] != 'uid-08' or len(reads) == 1]
            return [('new', [], 'UTC')] if hour == 23 else []

        def send(user):
            calls.append((user[0], user[3], user[4], user[5]))
            clock.advance(1)
            if user[0] == 'uid-00':
                raise n.DailySummaryDeliveryError('no device')

        db.get_users_for_daily_summary_indexed = select
        n._send_summary_notification = send
        for tick in range(7):
            wall['now'] = start + timedelta(minutes=tick * 15)
            asyncio.run(n.send_daily_summary_notification())
            if tick == 1:
                assert _schedule(n)['cohorts'][0]['parts'][0]['hour'] == 23
                assert ('uid-00', start, True, True) in calls
                assert _schedule(n)['cohorts'][1]['parts'][0]['uid'] == 'uid-16'
        assert reads.count(23) == 2
        assert reads.count(0) == 1
        assert [uid for uid, _, _, retry in calls if not retry and uid != 'new'] == [
            f'uid-{i:02d}' for i in range(26) if i != 8
        ]
        assert [call for call in calls if call[3]] == [('uid-00', start, True, True)]
        assert [call for call in calls if call[0] == 'new'] == [('new', start + timedelta(minutes=15), False, False)]
        assert _schedule(n)['cohorts'] == []


@pytest.mark.parametrize('after_commit', [False, True])
def test_admission_crash_and_missed_quarter_hour_are_recoverable(after_commit):
    with _loaded_job() as (n, db, redis, _fallbacks):
        start = datetime(2026, 10, 3, 16, 0, tzinfo=timezone.utc)
        wall = _fixed_clock(n, start)
        n.pytz = SimpleNamespace(utc=timezone.utc, all_timezones=['Asia/Kathmandu', 'UTC'], timezone=n.pytz.timezone)
        reads = []
        db.get_users_for_daily_summary_indexed = lambda zones, hour: reads.append((zones, hour)) or []
        asyncio.run(n.send_daily_summary_notification())
        reads.clear()
        wall['now'] += timedelta(minutes=30)
        write = n.summary_budget.write_job_cursor

        def crash(*args):
            if after_commit:
                write(*args)
            raise RuntimeError('worker stopped')

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(n.summary_budget, 'write_job_cursor', crash)
            with pytest.raises(RuntimeError, match='worker stopped'):
                asyncio.run(n.send_daily_summary_notification())
        assert not reads
        saved = _schedule(n)
        assert saved['admitted_utc'] == (wall['now'] if after_commit else start).isoformat()
        assert bool(saved['cohorts']) == after_commit
        assert n.summary_budget.cursor_cohort_utc(saved) is None
        assert n.summary_budget.cursor_hour(saved) is None
        assert n.summary_budget.cursor_uid(saved) is None
        assert not saved.get('retry_recipients')
        asyncio.run(n.send_daily_summary_notification())
        assert reads == [(['Asia/Kathmandu'], 22)]
        assert _schedule(n)['cohorts'] == []


def test_unlocked_sweep_cannot_claim_retries_or_overwrite_the_lock_holders_queue():
    with _loaded_job() as (n, db, redis, _fallbacks):
        now = datetime(2026, 10, 3, 23, tzinfo=timezone.utc)
        _fixed_clock(n, now)
        n._get_timezones_grouped_by_hour = lambda at: {at.hour: ['UTC']}
        saved = n.summary_budget.make_cursor(22, 'uid-00', now - timedelta(minutes=15))
        saved.update(retry_only=True, retry_recipients={'uid-00': True})
        n.summary_budget.write_job_cursor(n.summary_budget.job_cursor_key(), saved)
        before = redis.store.copy()
        db.get_users_for_daily_summary_indexed = lambda *_args: _users(1)
        attempts = []
        n._send_summary_notification = lambda user: attempts.append(user[3:6])
        assert asyncio.run(n.send_daily_summary_notification(run_locked=False)).ok
        assert attempts == [(now, False, False)]
        assert redis.store == before


def test_transient_cursor_read_failure_cannot_overwrite_the_saved_tail(monkeypatch):
    with _loaded_job() as (n, db, redis, _fallbacks):
        n._get_timezones_grouped_by_hour = lambda at: {22: ['UTC']}
        db.get_users_for_daily_summary_indexed = lambda *_args: _users(1)
        n._send_summary_notification = lambda user: None
        key = n.summary_budget.job_cursor_key()
        n.summary_budget.write_job_cursor(key, {'hour': 22, 'uid': 'previous-tail'})
        before = redis.store.copy()

        def unavailable(_key):
            raise RuntimeError('read unavailable')

        monkeypatch.setattr(redis, 'get', unavailable)
        assert asyncio.run(n.send_daily_summary_notification()).ok
        assert redis.store == before


def test_abandoned_worker_limit_is_shared_and_retains_the_next_turn():
    with _loaded_job() as (n, db, _redis, _fallbacks):
        now = datetime(2026, 10, 3, 23, tzinfo=timezone.utc)
        _fixed_clock(n, now)
        n._get_timezones_grouped_by_hour = lambda at: {at.hour: ['UTC']}
        n.summary_budget.write_job_cursor(
            n.summary_budget.job_cursor_key(), n.summary_budget.make_cursor(22, None, now - timedelta(minutes=15))
        )
        n.DAILY_SUMMARY_MAX_ABANDONED_USERS = 2
        db.get_users_for_daily_summary_indexed = lambda zones, hour: _users(12)
        attempted = []

        def timeout(user):
            attempted.append((user[3].hour, user[0]))
            if user[0] == 'uid-00':
                raise TimeoutError('abandoned')

        n._send_summary_notification = timeout
        assert not asyncio.run(n.send_daily_summary_notification()).complete
        assert len(attempted) == 16
        saved = _schedule(n)['cohorts']
        assert [(c['parts'][0]['hour'], c['parts'][0]['uid']) for c in saved] == [(22, 'uid-08'), (23, 'uid-08')]
        assert all(c['parts'][0]['retry_recipients'] == {'uid-00': True} for c in saved)


def test_next_execution_resumes_at_the_checkpointed_tail() -> None:
    with _loaded_job() as (notifications, notification_db, redis, _fallbacks):
        notifications._get_timezones_grouped_by_hour = lambda *_args: {22: ['UTC']}
        notification_db.get_users_for_daily_summary_indexed = lambda _tz, _hour: _users(9)
        notifications.summary_budget.write_job_cursor(
            notifications.summary_budget.job_cursor_key(),
            {'hour': 22, 'uid': 'uid-08'},
        )
        served: List[str] = []
        notifications._send_summary_notification = lambda user: served.append(user[0])

        asyncio.run(notifications.send_daily_summary_notification())

        assert served[0] == 'uid-08', 'the run must start at the tail the previous run could not reach'
        assert sorted(served) == [f'uid-{i:02d}' for i in range(9)], 'rotation still covers the head'
        assert _schedule(notifications)['cohorts'] == [], 'a complete pass clears the pending queue'


def test_a_partially_read_hour_group_does_not_clear_the_checkpoint() -> None:
    """A dropped timezone chunk is a partial enumeration. Finishing the run as if
    it were complete retires users the job never even listed."""
    with _loaded_job() as (notifications, notification_db, redis, fallbacks):
        notifications._get_timezones_grouped_by_hour = lambda *_args: {22: [f'tz-{i:02d}' for i in range(40)]}
        served: List[str] = []

        def read_users(timezones: List[str], _target_hour: int) -> List[Any]:
            if 'tz-30' in timezones:
                raise RuntimeError('firestore unavailable')
            return _users(3)

        notification_db.get_users_for_daily_summary_indexed = read_users
        notifications._send_summary_notification = lambda user: served.append(user[0])

        asyncio.run(notifications.send_daily_summary_notification())

        assert served == ['uid-00', 'uid-01', 'uid-02'], 'the chunk that did read is still served'
        pending = _schedule(notifications)['cohorts'][0]['parts']
        assert [p['zones'] for p in pending] == [[f'tz-{i:02d}' for i in range(30, 40)]]


def test_the_checkpoint_key_survives_the_hour_rollover() -> None:
    """The key used to carry the UTC hour, so the execution that wrote the tail
    and the execution that should resume it never shared a key."""
    from utils.other import daily_summary_budget

    assert daily_summary_budget.job_cursor_key() == daily_summary_budget.job_cursor_key()
    assert 'T' not in daily_summary_budget.job_cursor_key()


def test_job_end_summary_line_reports_the_counters() -> None:
    with _loaded_job() as (notifications, _db, _redis, _fallbacks):
        stats = notifications.DailySummaryJobStats(
            groups_attempted=2, groups_failed=1, attempted=10, succeeded=8, failed=1, timed_out=1, skipped_for_budget=5
        )
        line = stats.as_log()
        for fragment in ('attempted=10', 'succeeded=8', 'failed=1', 'timed_out=1', 'skipped_for_budget=5'):
            assert fragment in line


# ---------------------------------------------------------------- input bound


class _Conversation:
    def __init__(self, index: int, size: int) -> None:
        self.index = index
        self.size = size
        self.started_at = datetime(2026, 8, 23, tzinfo=timezone.utc) + timedelta(hours=index)


def _render(conversation: _Conversation) -> str:
    return 'x' * conversation.size


def test_truncation_bound_keeps_the_most_recent_conversations() -> None:
    from utils.other import daily_summary_budget

    conversations = [_Conversation(i, 100) for i in range(10)]
    bounded = daily_summary_budget.select_conversations_within_budget(conversations, 350, render=_render)

    assert bounded.truncated is True
    assert bounded.dropped == 7
    assert [c.index for c in bounded.conversations] == [7, 8, 9], 'most recent first, chronological order preserved'
    assert bounded.rendered_chars <= 350


def test_truncation_bound_is_a_no_op_under_the_cap() -> None:
    from utils.other import daily_summary_budget

    conversations = [_Conversation(i, 10) for i in range(5)]
    bounded = daily_summary_budget.select_conversations_within_budget(conversations, 10_000, render=_render)

    assert bounded.truncated is False
    assert [c.index for c in bounded.conversations] == [0, 1, 2, 3, 4]


def test_truncation_bound_always_keeps_one_conversation() -> None:
    from utils.other import daily_summary_budget

    conversations = [_Conversation(0, 1_000_000), _Conversation(1, 1_000_000)]
    bounded = daily_summary_budget.select_conversations_within_budget(conversations, 100, render=_render)

    assert len(bounded.conversations) == 1
    assert bounded.conversations[0].index == 1, 'the single kept conversation is the most recent one'
    assert bounded.dropped == 1


def test_a_nonpositive_budget_falls_back_to_the_bound_not_past_it() -> None:
    """Returning the whole day for max_chars <= 0 removed the only protection
    against the context overflow this bound exists for."""
    from utils.other import daily_summary_budget

    conversations = [_Conversation(i, 100) for i in range(10)]
    bounded = daily_summary_budget.select_conversations_within_budget(conversations, 0, render=_render)

    assert bounded.rendered_chars <= daily_summary_budget.DEFAULT_MAX_HISTORY_CHARS
    assert len(bounded.conversations) == 10, 'a small day still fits under the fallback bound'

    bounded = daily_summary_budget.select_conversations_within_budget(
        [_Conversation(i, 200_000) for i in range(5)], -1, render=_render
    )
    assert bounded.truncated is True, 'the fallback bound is applied, not skipped'


def test_an_unrenderable_conversation_is_dropped_and_counted() -> None:
    """Keeping it at zero cost only moved the failure into the summary render,
    where it costs the whole recap instead of one conversation."""
    from utils.other import daily_summary_budget

    def render(conversation: _Conversation) -> str:
        if conversation.index == 1:
            raise ValueError('unrenderable segment')
        return 'x' * conversation.size

    conversations = [_Conversation(i, 10) for i in range(3)]
    bounded = daily_summary_budget.select_conversations_within_budget(conversations, 10_000, render=render)

    assert [c.index for c in bounded.conversations] == [0, 2]
    assert bounded.dropped == 1


def test_a_renderer_that_fails_for_everything_still_hands_the_day_over() -> None:
    """If nothing renders the fault is the renderer, not the conversations, and
    dropping the whole day would turn that into a silently missing recap."""
    from utils.other import daily_summary_budget

    def render(_conversation: _Conversation) -> str:
        raise ImportError('renderer unavailable')

    conversations = [_Conversation(i, 10) for i in range(3)]
    bounded = daily_summary_budget.select_conversations_within_budget(conversations, 10_000, render=render)

    assert bounded.conversations == conversations
    assert bounded.truncated is False


def test_truncation_bound_tolerates_naive_and_missing_timestamps() -> None:
    from utils.other import daily_summary_budget

    naive = _Conversation(1, 10)
    naive.started_at = datetime(2026, 8, 23, 5)
    undated = _Conversation(2, 10)
    undated.started_at = None
    bounded = daily_summary_budget.select_conversations_within_budget([naive, undated], 10_000, render=_render)

    assert len(bounded.conversations) == 2


# ------------------------------------------------------------- cursor helpers


def test_rotate_to_starts_at_the_checkpoint_and_wraps() -> None:
    from utils.other import daily_summary_budget

    assert daily_summary_budget.rotate_to([0, 1, 2, 3], 2) == [2, 3, 0, 1]
    assert daily_summary_budget.rotate_to([0, 1, 2, 3], None) == [0, 1, 2, 3]
    assert daily_summary_budget.rotate_to([0, 1, 2, 3], 9) == [0, 1, 2, 3], 'a stale cursor must not strand anyone'


def test_cursor_helpers_are_fail_soft_when_redis_is_down() -> None:
    with _loaded_job() as (notifications, _db, redis, _fallbacks):
        budget = notifications.summary_budget
        redis.fail = True

        assert budget.read_job_cursor('k') is None
        budget.write_job_cursor('k', {'hour': 1, 'uid': 'u'})
        budget.clear_job_cursor('k')


def test_job_survives_a_redis_outage_end_to_end() -> None:
    with _loaded_job() as (notifications, notification_db, redis, _fallbacks):
        redis.fail = True
        notifications._get_timezones_grouped_by_hour = lambda *_args: {22: ['UTC']}
        notification_db.get_users_for_daily_summary_indexed = lambda _tz, _hour: _users(3)
        served: List[str] = []
        notifications._send_summary_notification = lambda user: served.append(user[0])

        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert outcome.ok is True
        assert len(served) == 3, 'losing the checkpoint costs a re-walk, never a summary'


# ------------------------------------------------- memory review card on the real send


class _FakeConversation:
    def __init__(self) -> None:
        self.id = 'convo-1'
        self.discarded = False
        self.transcript_segments = ['segment']
        self.started_at = datetime(2026, 8, 23, 9, tzinfo=timezone.utc)
        # The pre-LLM summary-content gate (flip-review F-12) declines a day
        # whose conversations carry titles only; these tests pin the send path,
        # so the fixture carries body content.
        self.apps_results: list = []
        self.structured = SimpleNamespace(overview='You shipped the thing.')


@contextmanager
def _loaded_send_path(
    memories_learned: List[Dict[str, Any]],
) -> Iterator[Tuple[ModuleType, List[Any], Dict[str, Any]]]:
    """Load the job with the real NotificationMessage so FCM serialization is exercised.

    The generator stub behaves like the real one: ``memories_learned`` is a
    *parameter* it echoes into the summary, never something it reads for itself.
    A stub that returned the refs regardless of what it was passed would pass
    whether or not the scheduled path selects them — which is exactly how the
    card shipped dead.
    """

    async def no_async_work(*_args: Any, **_kwargs: Any) -> None:
        return None

    sends: List[Any] = []
    seen: Dict[str, Any] = {}
    summary_data = {
        'day_emoji': '📅',
        'headline': 'A good day',
        'overview': 'You shipped the thing.',
    }

    def generate(*args: Any, memories_learned: Any = None, **_kwargs: Any) -> Dict[str, Any]:
        seen['generator_args'] = args
        seen['generator_kwarg'] = memories_learned
        return {**summary_data, 'memories_learned': list(memories_learned or [])}

    def select_payload(uid: str, conversations: Any, window_start: Any, window_end: Any) -> List[Dict[str, Any]]:
        seen['selection_args'] = (uid, [c.id for c in conversations], window_start, window_end)
        return memories_learned

    stubs = {
        'database.account_deletion_marker': _module(
            'database.account_deletion_marker',
            account_deletion_blocks_user_work=lambda _uid: False,
        ),
        'database._client': AutoMockModule('database._client'),
        'database.conversations': _module(
            'database.conversations',
            get_conversations=lambda *_a, **_k: [{'is_locked': False}],
        ),
        'database.notifications': _module(
            'database.notifications',
            get_users_for_daily_summary_indexed=lambda *_a, **_k: [],
            get_users_token_in_timezones=lambda *_a, **_k: [],
        ),
        'database.redis_db': _module(
            'database.redis_db',
            try_acquire_daily_summary_lock=lambda *_args: True,
            # Declines before the LLM call hand the day back instead of sitting on the 2h key.
            release_daily_summary_lock=lambda *_args: None,
            try_acquire_notifications_job_run_lock=lambda *_args, **_kwargs: True,
            release_notifications_job_run_lock=lambda *_args, **_kwargs: None,
            r=FakeRedis(),
        ),
        'utils.conversations.recap_cards': _module(
            'utils.conversations.recap_cards', app_cards=lambda _uid, rows: rows, whole_ids=None
        ),
        'utils.conversations.factory': _module(
            'utils.conversations.factory',
            deserialize_conversation=lambda _v: _FakeConversation(),
            deserialize_conversations=lambda items: [_FakeConversation() for _ in items],
        ),
        'utils.conversations.render': _module('utils.conversations.render', conversations_to_string=lambda _c: 'text'),
        'utils.llm.external_integrations': _module(
            'utils.llm.external_integrations',
            generate_comprehensive_daily_summary=generate,
        ),
        'utils.notifications': _module(
            'utils.notifications',
            send_bulk_notification=no_async_work,
            send_notification_detailed=lambda *args, **kwargs: sends.append((args, kwargs)) or (["tok1"], [], []),
        ),
        'utils.observability.fallback': _module('utils.observability.fallback', record_fallback=RecordedFallbacks()),
        'utils.webhooks': _module('utils.webhooks', day_summary_webhook=no_async_work),
        # The first-week silence pass reads its experiment rule there; the real module loads the Firestore SDK.
        'utils.omi_flags': _module('utils.omi_flags', resolve=lambda *_a: None, rollout_hash=lambda *_a: 0.0),
        'utils.mass_sends': _module('utils.mass_sends', skips=lambda: lambda _uid: False),
        'database.daily_summaries': _module(
            'database.daily_summaries',
            get_daily_summary_by_date=lambda *_args: None,
            create_daily_summary_if_absent=lambda uid, data: ('summary-id', True, data),
            mark_daily_summary_delivery_completed=lambda *_args: None,
        ),
    }
    with stub_modules(stubs):
        notifications = load_module_fresh(
            'utils.other.notifications',
            str(BACKEND_DIR / 'utils' / 'other' / 'notifications.py'),
        )
        # The selection itself is a Firestore read; the job's obligation under
        # test is that it makes the call and threads the result through.
        notifications.memories_learned_payload = select_payload
        _stub_recap_inputs(notifications)
        yield notifications, sends, seen


_MEMORY = {'memory_id': 'mem-1', 'content': 'Ships on Tuesdays', 'category': 'work'}


def test_scheduled_send_carries_the_memory_review_card() -> None:
    """Regression (#12635 review): the scheduled job called the generator without
    ``memories_learned``, so the parameter kept its None default, the summary's
    list was always empty, and the block was never attached on the only path real
    users receive. The card was dead in production as shipped."""

    with _loaded_send_path([_MEMORY]) as (notifications, sends, seen):
        notifications._send_summary_notification(('uid-00', ['token-00']))

        assert seen['generator_kwarg'] == [_MEMORY], 'the scheduled path must select the day\'s memories'
        assert seen['selection_args'][0] == 'uid-00'
        assert seen['selection_args'][1] == ['convo-1'], 'selection is scoped to the bounded conversation set'
        assert len(sends) == 1
        args, _kwargs = sends[0]
        payload = args[3]
        blocks = json.loads(payload['content_blocks'])
        assert blocks[0]['type'] == 'memoryReviewCard'
        assert blocks[0]['summaryId'] == 'summary-id'
        assert blocks[0]['items'] == [{'memoryId': 'mem-1', 'content': 'Ships on Tuesdays', 'category': 'work'}]
        assert payload['text'] == 'You shipped the thing.'
        assert args[2] == 'You shipped the thing.'


def test_scheduled_send_omits_the_card_when_no_memories_were_learned() -> None:
    with _loaded_send_path([]) as (notifications, sends, _seen):
        notifications._send_summary_notification(('uid-00', ['token-00']))

        assert len(sends) == 1
        args, _kwargs = sends[0]
        payload = args[3]
        assert 'content_blocks' not in payload, 'no card is sent when the day produced nothing to review'
        assert payload['text'] == 'You shipped the thing.', 'the message text is identical either way'
        assert args[2] == 'You shipped the thing.'


def test_an_oversized_card_costs_the_card_not_the_notification() -> None:
    """FCM rejects the whole message past 4KB of data, so an unbounded card would
    take the recap down with it rather than degrade."""
    huge = [{'memory_id': f'mem-{i}', 'content': 'x' * 900, 'category': 'work'} for i in range(6)]
    with _loaded_send_path(huge) as (notifications, sends, _seen):
        notifications._send_summary_notification(('uid-00', ['token-00']))

        assert len(sends) == 1, 'the summary must still be sent'
        payload = sends[0][0][3]
        assert 'content_blocks' not in payload
        assert payload['text'] == 'You shipped the thing.'


def test_checkpoint_resumes_original_recipients_after_hour_and_noon_rollover() -> None:
    with _loaded_job() as (notifications, notification_db, redis, _fallbacks):
        now = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)
        original = now - timedelta(hours=1)

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        notifications.datetime = FixedDateTime
        notifications.summary_budget.write_job_cursor(
            notifications.summary_budget.job_cursor_key(),
            notifications.summary_budget.make_cursor(11, 'tail', original),
        )
        reads = []

        def selector(zones, hour):
            reads.append((zones, hour))
            return [('tail', [], 'UTC')] if zones == ['UTC'] and hour == 11 else []

        # Exercise real timezone grouping with the saved instant. Narrowing
        # tzdata avoids unrelated empty groups without stubbing the builder.
        notifications.pytz = SimpleNamespace(
            utc=timezone.utc, all_timezones=['UTC'], timezone=lambda name: timezone.utc
        )
        notification_db.get_users_for_daily_summary_indexed = selector
        served = []
        notifications._send_summary_notification = lambda user: served.append(
            (user[0], notifications._display_date_for_now(user[2], user[3]))
        )
        outcome = asyncio.run(notifications.send_daily_summary_notification())

        assert outcome.ok and outcome.complete
        assert reads == [(['UTC'], 11), (['UTC'], 12)]
        assert served == [('tail', original.date() - timedelta(days=1))]
        assert _schedule(notifications)['cohorts'] == []


def test_incomplete_saved_cohort_is_retained_instead_of_replaced_by_current_hour() -> None:
    with _loaded_job() as (notifications, notification_db, redis, _fallbacks):
        now = datetime(2026, 10, 3, 23, 0, tzinfo=timezone.utc)
        original = now - timedelta(hours=1)

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        notifications.datetime = FixedDateTime
        notifications._get_timezones_grouped_by_hour = lambda at: {at.hour: ['UTC']}
        notifications.summary_budget.write_job_cursor(
            notifications.summary_budget.job_cursor_key(),
            notifications.summary_budget.make_cursor(22, 'tail', original),
        )
        reads = []

        def unavailable(zones, hour):
            reads.append(hour)
            raise RuntimeError('query unavailable')

        notification_db.get_users_for_daily_summary_indexed = unavailable
        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert not outcome.ok and not outcome.complete
        assert reads == [22, 23]
        saved = notifications.summary_budget.read_job_cursor(notifications.summary_budget.job_cursor_key())
        assert notifications.summary_budget.cursor_cohort_utc(saved['cohorts'][0]) == original


def test_a_cursor_stuck_past_its_staleness_bound_is_abandoned_so_current_recipients_are_not_starved() -> None:
    """A recipient who can never succeed (an invalid token, say) keeps getting
    retried and rewriting the checkpoint every tick, which renews its Redis TTL
    and defeats the staleness bound documented in daily_summary_budget.py. That
    pins every execution on the same dead cohort forever, and the *current*
    cohort below is never reached -- every other recipient's recap silently
    stops too, for as long as the one broken recipient keeps failing."""
    with _loaded_job() as (notifications, notification_db, redis, _fallbacks):
        now = datetime(2026, 10, 9, 6, 0, tzinfo=timezone.utc)
        stuck_at = now - timedelta(seconds=notifications.summary_budget.JOB_CURSOR_TTL_SECONDS, hours=1)

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        notifications.datetime = FixedDateTime
        notifications._get_timezones_grouped_by_hour = lambda at: {at.hour: ['UTC']}
        notifications.summary_budget.write_job_cursor(
            notifications.summary_budget.job_cursor_key(),
            notifications.summary_budget.make_cursor(stuck_at.hour, 'stuck-uid', stuck_at),
        )
        reads = []

        def selector(zones, hour):
            reads.append(hour)
            return []

        notification_db.get_users_for_daily_summary_indexed = selector
        outcome = asyncio.run(notifications.send_daily_summary_notification())

        assert reads == [now.hour], 'the dead cohort must not be re-queried; only the current cohort runs'
        assert outcome.ok and outcome.complete
        saved = notifications.summary_budget.read_job_cursor(notifications.summary_budget.job_cursor_key())
        assert saved['cohorts'] == [], 'the stale cohort must be cleared'


def test_due_local_hours_include_half_and_quarter_hour_zones() -> None:
    with _loaded_job() as (notifications, _db, _redis, _fallbacks):
        now = datetime(2026, 10, 3, 16, 15, tzinfo=timezone.utc)
        grouped = notifications._get_timezones_grouped_by_hour(now)
        assert 'Asia/Kathmandu' in grouped[22]
        assert 'Asia/Kolkata' in grouped[21]
        assert notifications._display_date_for_now('Asia/Kathmandu', now) == now.date()


def test_saved_half_hour_zone_cohort_survives_rollover_inside_the_same_utc_hour() -> None:
    with _loaded_job() as (notifications, notification_db, _redis, _fallbacks):
        now = datetime(2026, 10, 3, 16, 30, tzinfo=timezone.utc)
        original = now - timedelta(minutes=15)

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        notifications.datetime = FixedDateTime
        real_pytz = notifications.pytz
        notifications.pytz = SimpleNamespace(
            utc=timezone.utc, all_timezones=['Asia/Kolkata'], timezone=real_pytz.timezone
        )
        notifications.summary_budget.write_job_cursor(
            notifications.summary_budget.job_cursor_key(),
            notifications.summary_budget.make_cursor(21, 'tail', original),
        )
        reads = []

        def selector(zones, hour):
            reads.append((zones, hour))
            return [('tail', [], 'Asia/Kolkata')] if hour == 21 else []

        notification_db.get_users_for_daily_summary_indexed = selector
        served = []
        notifications._send_summary_notification = lambda user: served.append((user[0], user[3]))
        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert outcome.ok and outcome.complete
        assert reads == [(['Asia/Kolkata'], 21), (['Asia/Kolkata'], 22)]
        assert served == [('tail', original)]


def _final_tick_failure_job(notifications, notification_db, failure_kind, failures):
    """Twelve hour-11 recipients at 11:45 UTC; ``uid-00`` fails ``failures`` times."""
    original = datetime(2026, 10, 3, 11, 45, tzinfo=timezone.utc)
    clock = {'now': original}

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            now = clock['now']
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    notifications.datetime = FixedDateTime
    notifications.pytz = SimpleNamespace(utc=timezone.utc, all_timezones=['UTC'], timezone=lambda name: timezone.utc)
    users = [(f'uid-{i:02}', [], 'UTC') for i in range(12)]
    reads: List[int] = []

    def selector(zones, hour):
        reads.append(hour)
        return users if hour == 11 else []

    notification_db.get_users_for_daily_summary_indexed = selector
    attempts: List[Tuple[Any, ...]] = []
    failure = {
        'generation': RuntimeError('generation failed'),
        'delivery': notifications.DailySummaryDeliveryError('delivery failed'),
        'timeout': TimeoutError('worker timed out'),
    }[failure_kind]
    remaining = {'failures': failures}

    def worker(user):
        attempts.append((user[0], notifications._display_date_for_now(user[2], user[3]), user[4], user[5]))
        if user[0] == 'uid-00' and remaining['failures']:
            remaining['failures'] -= 1
            raise failure

    notifications._send_summary_notification = worker
    return original, clock, reads, attempts


@pytest.mark.parametrize('failure_kind', ['generation', 'delivery', 'timeout'])
def test_final_tick_failure_is_retried_alone_across_noon(failure_kind) -> None:
    with _loaded_job() as (notifications, notification_db, redis, _fallbacks):
        original, clock, reads, attempts = _final_tick_failure_job(
            notifications, notification_db, failure_kind, failures=1
        )

        outcome = asyncio.run(notifications.send_daily_summary_notification())
        assert not outcome.ok and not outcome.complete
        saved = notifications.summary_budget.read_job_cursor(notifications.summary_budget.job_cursor_key())
        (part,) = saved['cohorts'][0]['parts']
        assert part['retry_recipients'] == {'uid-00': failure_kind in ('delivery', 'timeout')}
        assert part['retry_only'] is True, 'the partition was fully walked; only the failure is owed'
        assert notifications.summary_budget.cursor_cohort_utc(saved['cohorts'][0]) == original
        first_pass = len(attempts)

        clock['now'] = original + timedelta(minutes=15)
        outcome = asyncio.run(notifications.send_daily_summary_notification())

        assert outcome.ok and outcome.complete
        assert reads == [11, 11, 12], 'the current cohort runs in the same tick as the retry'
        assert _schedule(notifications)['cohorts'] == []
        retry_pass = attempts[first_pass:]
        assert [attempt[0] for attempt in retry_pass] == ['uid-00'], 'served recipients are not re-walked'
        assert retry_pass[0][1] == original.date() - timedelta(days=1)
        assert retry_pass[0][2:] == (failure_kind in ('delivery', 'timeout'), True)


@pytest.mark.parametrize('failure_kind', ['generation', 'delivery', 'timeout'])
def test_a_recipient_that_fails_its_retry_does_not_pin_the_cohort(failure_kind, caplog) -> None:
    """One dead recipient (no deliverable device, say) used to keep the cohort
    open until the 2h staleness cutoff, starving every current cohort behind it."""
    with _loaded_job() as (notifications, notification_db, redis, _fallbacks):
        original, clock, reads, attempts = _final_tick_failure_job(
            notifications, notification_db, failure_kind, failures=99
        )

        asyncio.run(notifications.send_daily_summary_notification())
        clock['now'] = original + timedelta(minutes=15)
        with caplog.at_level(logging.WARNING):
            outcome = asyncio.run(notifications.send_daily_summary_notification())

        assert outcome.ok and outcome.complete
        assert reads == [11, 11, 12]
        assert _schedule(notifications)['cohorts'] == []
        assert [attempt[0] for attempt in attempts].count('uid-00') == 2
        assert 'daily_summary_retry_exhausted uid=uid-00' in caplog.text


def test_a_partial_query_preserves_the_unread_chunk_and_retries_only_the_failed_user() -> None:
    with _loaded_job() as (notifications, notification_db, redis, _fallbacks):
        notifications._get_timezones_grouped_by_hour = lambda *_args: {22: [f'tz-{i:02d}' for i in range(40)]}

        def read_users(timezones: List[str], _target_hour: int) -> List[Any]:
            if 'tz-30' in timezones:
                raise RuntimeError('firestore unavailable')
            return _users(3)

        def worker(user: Tuple[Any, ...]) -> None:
            if user[0] == 'uid-01':
                raise RuntimeError('generation failed')

        notification_db.get_users_for_daily_summary_indexed = read_users
        notifications._send_summary_notification = worker

        asyncio.run(notifications.send_daily_summary_notification())

        saved = notifications.summary_budget.read_job_cursor(notifications.summary_budget.job_cursor_key())
        retry, unread = saved['cohorts'][0]['parts']
        assert retry['retry_recipients'] == {'uid-01': False}
        assert retry['retry_only'] and not unread['retry_only']
        assert unread['zones'][0] == 'tz-30'


def test_recipient_metrics_and_appended_summary_fields(caplog) -> None:
    with _loaded_job() as (notifications, db, _redis, _fallbacks):
        metrics = notifications.daily_summary_metrics
        before_failed = metrics.RECIPIENTS.labels(outcome='failed')._value.get()
        before_selected = metrics.RECIPIENTS.labels(outcome='selected')._value.get()
        before_incomplete = metrics.COHORT_COMPLETE.labels(outcome='incomplete')._value.get()
        notifications._get_timezones_grouped_by_hour = lambda _at: {22: ['UTC']}
        db.get_users_for_daily_summary_indexed = lambda *_args: _users(3)

        def worker(user):
            if user[0] == 'uid-01':
                raise RuntimeError('persistently failing recipient')

        notifications._send_summary_notification = worker
        cohort = datetime(2026, 10, 3, 22, tzinfo=timezone.utc)
        _fixed_clock(notifications, cohort + timedelta(minutes=15))
        notifications.summary_budget.write_job_cursor(
            notifications.summary_budget.job_cursor_key(),
            notifications.summary_budget.make_cursor(22, 'uid-01', cohort),
        )
        with caplog.at_level('INFO'):
            result = asyncio.run(notifications.send_daily_summary_notification())
        assert not result.complete
        assert metrics.RECIPIENTS.labels(outcome='selected')._value.get() - before_selected == 3
        assert metrics.RECIPIENTS.labels(outcome='failed')._value.get() - before_failed == 1
        assert metrics.COHORT_COMPLETE.labels(outcome='incomplete')._value.get() - before_incomplete == 1
        line = next(
            record.message for record in caplog.records if record.message.startswith('daily_summary_job_summary')
        )
        fields = dict(field.split('=', 1) for field in line.split()[1:])
        assert fields['complete'] == 'False'
        assert fields['failed'] == '1'
        assert fields['attempted'] == '3'
        assert fields['cohort_utc'] == cohort.isoformat()
        assert line.endswith('cursor_age_seconds=900.0 resumed=True')


@pytest.mark.parametrize(
    'created,retry,expected',
    [(True, False, 'generated'), (True, True, 'generated_retry'), (False, False, 'suppressed_existing')],
)
def test_current_day_generation_metric(created, retry, expected) -> None:
    with _loaded_job() as (notifications, _db, _redis, _fallbacks):
        metrics = notifications.daily_summary_metrics
        before = {
            outcome: metrics.RECIPIENTS.labels(outcome=outcome)._value.get() for outcome in metrics.RECIPIENT_OUTCOMES
        }
        notifications._generate_and_store_daily_summary = lambda *_a, **_k: (
            {'id': 'recap', 'notification_delivery_completed': True},
            created,
            None,
        )
        notifications._send_summary_notification(('uid', [], 'UTC', None, False, retry))
        assert {
            outcome: metrics.RECIPIENTS.labels(outcome=outcome)._value.get() - before[outcome] for outcome in before
        } == {outcome: int(outcome == expected) for outcome in before}


@functools.lru_cache(maxsize=1)
def _recap_log_metric_specs() -> Dict[str, Dict[str, Any]]:
    """Execute the workflow's embedded LogMetric builder; return {metric name: LogMetric body}."""
    import json

    workflow = yaml.load(
        (BACKEND_DIR.parent / '.github/workflows/gcp_notifications_job.yml').read_text(), Loader=yaml.BaseLoader
    )
    step = next(
        step
        for step in workflow['jobs']['deploy']['steps']
        if step['name'] == 'Provision daily recap outcome log metrics'
    )
    builder = step['run'].split("<<'PY_LOG_METRICS'\n", 1)[1].split('\nPY_LOG_METRICS', 1)[0]
    with tempfile.TemporaryDirectory() as target:
        subprocess.run([sys.executable, '-', target], input=builder, text=True, check=True)
        return {path.stem: json.loads(path.read_text()) for path in Path(target).glob('*.json')}


def _extract(extractor: str, payload: str) -> str:
    """Apply a Cloud Logging REGEXP_EXTRACT(textPayload, "...") extractor the way Logging does."""
    match = re.fullmatch(r'REGEXP_EXTRACT\(textPayload, "(.+)"\)', extractor)
    assert match, extractor
    found = re.search(match.group(1), payload)
    return found.group(1) if found else ''


def _text_payload(record: Any) -> str:
    # logging.basicConfig in modal/job.py writes LEVEL:logger:message to stderr -> textPayload.
    return f'{record.levelname}:utils.other.notifications:{record.getMessage()}'


@pytest.mark.parametrize('created,retry', [(True, False), (True, True), (False, False)])
def test_generated_log_line_feeds_the_recap_log_metric(caplog, created, retry) -> None:
    """The durable core-feature counter counts exactly current-day generations.

    The job's Prometheus counters never reached Cloud Monitoring (the sidecar's
    exports were rejected), so this log line is the outcome signal. A filter
    token or extractor that drifts from the emitted text is the same outage as no
    signal at all.
    """
    spec = _recap_log_metric_specs()['daily_summary_recap_generated']
    token = spec['filter'].split('textPayload:"', 1)[1].rstrip('"')
    with _loaded_job() as (notifications, _db, _redis, _fallbacks):
        notifications._generate_and_store_daily_summary = lambda *_a, **_k: (
            {'id': 'recap', 'notification_delivery_completed': True},
            created,
            None,
        )
        with caplog.at_level('INFO'):
            notifications._send_summary_notification(('uid-7', [], 'UTC', None, False, retry))
    payloads = [_text_payload(r) for r in caplog.records if token in _text_payload(r)]
    assert len(payloads) == int(created)
    for payload in payloads:
        assert _extract(spec['labelExtractors']['retry'], payload) == str(retry)


def test_failed_log_line_feeds_the_recap_failure_log_metric(caplog) -> None:
    spec = _recap_log_metric_specs()['daily_summary_user_failed']
    token = spec['filter'].split('textPayload:"', 1)[1].rstrip('"')
    with _loaded_job() as (notifications, _db, _redis, _fallbacks):

        class APIConnectionError(Exception):
            pass

        def worker(user):
            if user[0] == 'uid-01':
                raise APIConnectionError('Connection error.')

        notifications._send_summary_notification = worker
        with caplog.at_level('INFO'):
            asyncio.run(notifications._send_bulk_summary_notification(_users(3), target_hour=22))
    payloads = [_text_payload(r) for r in caplog.records if token in _text_payload(r)]
    assert len(payloads) == 1
    assert _extract(spec['labelExtractors']['reason'], payloads[0]) == 'generation_error'
    assert _extract(spec['labelExtractors']['error_type'], payloads[0]) == 'APIConnectionError'


def test_cursor_age_metric_retains_abandonment_signature_then_resets_on_fresh_tick() -> None:
    with _loaded_job() as (notifications, db, _redis, _fallbacks):
        now = datetime(2026, 10, 9, 22, tzinfo=timezone.utc)
        original = now - timedelta(days=6)

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        notifications.datetime = FixedDateTime
        notifications._get_timezones_grouped_by_hour = lambda _at: {22: ['UTC']}
        db.get_users_for_daily_summary_indexed = lambda *_args: []
        notifications.summary_budget.write_job_cursor(
            notifications.summary_budget.job_cursor_key(),
            notifications.summary_budget.make_cursor(22, 'failing-recipient', original),
        )
        assert asyncio.run(notifications.send_daily_summary_notification()).complete
        assert notifications.daily_summary_metrics.RESUMED_COHORT_AGE._value.get() == 518400
        assert asyncio.run(notifications.send_daily_summary_notification()).complete
        assert notifications.daily_summary_metrics.RESUMED_COHORT_AGE._value.get() == 0


def test_skipped_local_hour_is_due_once_at_spring_forward():
    with _loaded_job() as (n, db, _redis, _fallbacks):
        zone = 'America/New_York'
        n.pytz = SimpleNamespace(utc=timezone.utc, all_timezones=[zone], timezone=n.pytz.timezone)
        jump = datetime(2026, 3, 8, 7, tzinfo=timezone.utc)
        wall = _fixed_clock(n, jump - timedelta(minutes=15))
        reads = []
        db.get_users_for_daily_summary_indexed = lambda zones, hour: reads.append((zones, hour)) or []
        asyncio.run(n.send_daily_summary_notification())
        reads.clear()
        wall['now'] = jump + timedelta(minutes=15)  # missed the transition tick
        asyncio.run(n.send_daily_summary_notification())
        assert sorted(reads) == [([zone], 2), ([zone], 3)]


def test_repeated_midnight_includes_both_occurrences():
    with _loaded_job() as (n, *_):
        day = datetime(2026, 11, 1).date()
        start, end = n.local_day_bounds_utc(day, 'America/Havana')
        assert start == datetime(2026, 11, 1, 4, tzinfo=timezone.utc)
        assert end + timedelta(microseconds=1) == start + timedelta(hours=25)
