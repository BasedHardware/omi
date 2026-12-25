"""The skip-day silence push experiment: the wearer index, who is due, each arm's treatment, caps and outcomes."""

from __future__ import annotations

import asyncio
import json
import fnmatch
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest
import pytz

import database.redis_db as redis_db
import utils.other.first_week_silence_push as first_week
import utils.other.silent_device_push as old_push
import utils.other.skip_day_silence_push as push
from database.notifications import DatedConversation, NewestConversation, SeenConversation
from database.skip_day_silence_push import PendantRow
from tests.unit.fixtures.deletion_marks import DeletionMarks
from utils.notification_dispatch import NotificationDispatchOutcome, NotificationDispatchStatus, NotificationKind
from utils.omi_flags import FlagRule, Resolved, Snapshot


def _write_rule(
    monkeypatch: pytest.MonkeyPatch, active: bool = True, variant: Optional[str] = None, **payload: Any
) -> None:
    """Write this push's Omi rule, its payload carrying the given fields."""
    key = push.FLAG_KEY
    rule = FlagRule(
        key, active=active, rollout_percentage=100.0, variant=variant, payload=json.dumps(payload) if payload else None
    )
    monkeypatch.setattr(push.push_rule.omi_flags, 'snapshot', lambda: Snapshot(rules={key: rule}))


LA = pytz.timezone('America/Los_Angeles')
# 10:05 in Los Angeles (PST, UTC-8): the first tick of the send hour.
NOW = datetime(2026, 12, 2, 18, 5, tzinfo=timezone.utc)


def _uid_in(arm: str) -> str:
    return next(f'uid-{n}' for n in range(1000) if push.arm_for(f'uid-{n}') == arm)


TEST_UID, CONTROL_UID = _uid_in(push.TEST), _uid_in(push.CONTROL)


def _row(
    ended_at: datetime, source: Optional[str] = 'omi', platform: Optional[str] = 'ios', minutes: int = 0
) -> DatedConversation:
    return DatedConversation(ended_at - timedelta(minutes=minutes), ended_at, source, platform, ())


class FakeRedis:
    """The Redis calls the three claims modules make, with expiry on the world's clock."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.data: Dict[str, Any] = {}
        self.expiry: Dict[str, float] = {}

    def _live(self, key: str) -> bool:
        if key in self.expiry and self.expiry[key] <= self.clock():
            self.data.pop(key, None)
            self.expiry.pop(key, None)
        return key in self.data

    def keys(self, pattern: str = '*') -> List[str]:
        return sorted(
            key for key in list(self.data) if self._live(key) and self.data[key] != {} and fnmatch.fnmatch(key, pattern)
        )

    def get(self, key: str) -> Optional[str]:
        return str(self.data[key]) if self._live(key) else None

    def mget(self, keys: List[str]) -> List[Optional[str]]:
        return [self.get(key) for key in keys]

    def set(self, key: str, value: Any, nx: bool = False, ex: Optional[int] = None) -> Optional[bool]:
        if nx and self._live(key):
            return None
        self.data[key] = str(value)
        self.expiry.pop(key, None)
        if ex is not None:
            self.expiry[key] = self.clock() + ex
        return True

    def exists(self, key: str) -> int:
        return int(self._live(key))

    def delete(self, key: str) -> int:
        found = self._live(key)
        self.data.pop(key, None)
        self.expiry.pop(key, None)
        return int(found)

    def ttl(self, key: str) -> int:
        if not self._live(key):
            return -2
        return int(self.expiry[key] - self.clock()) if key in self.expiry else -1

    def incr(self, key: str) -> int:
        value = int(self.data[key]) + 1 if self._live(key) else 1
        self.data[key] = str(value)
        return value

    def expire(self, key: str, seconds: int) -> bool:
        if not self._live(key):
            return False
        self.expiry[key] = self.clock() + seconds
        return True

    def _hash(self, key: str) -> Dict[str, str]:
        if not self._live(key):
            self.data[key] = {}
        return self.data[key]

    def hset(self, key: str, field: Optional[str] = None, value: Any = None, mapping: Any = None) -> int:
        target = self._hash(key)
        items = dict(mapping or {})
        if field is not None:
            items[field] = value
        target.update({str(k): str(v) for k, v in items.items()})
        return len(items)

    def hsetnx(self, key: str, field: str, value: Any) -> int:
        target = self._hash(key)
        if field in target:
            return 0
        target[field] = str(value)
        return 1

    def hgetall(self, key: str) -> Dict[str, str]:
        return dict(self.data[key]) if self._live(key) else {}

    def hdel(self, key: str, field: str) -> int:
        return int(self._live(key) and self.data[key].pop(field, None) is not None)

    def _zset(self, key: str, create: bool = False) -> Dict[str, float]:
        if self._live(key):
            return self.data[key]
        if create:
            self.data[key] = {}
            return self.data[key]
        return {}

    def zadd(self, key: str, mapping: Dict[str, float]) -> int:
        # No GT, NX or XX flags: prod Redis's version is not pinned in the repo, and GT needs 6.2.
        target = self._zset(key, create=True)
        for member, score in mapping.items():
            target[member] = float(score)
        return len(mapping)

    def zscore(self, key: str, member: str) -> Optional[float]:
        return self._zset(key).get(member)

    @staticmethod
    def _bound(value: Any) -> Tuple[float, bool]:
        text = str(value)
        if text in ('-inf', '+inf', 'inf'):
            return float(text), False
        if text.startswith('('):
            return float(text[1:]), True
        return float(text), False

    def _in(self, score: float, low: Any, high: Any) -> bool:
        (lo, lo_open), (hi, hi_open) = self._bound(low), self._bound(high)
        return (score > lo if lo_open else score >= lo) and (score < hi if hi_open else score <= hi)

    def zrangebyscore(self, key: str, low: Any, high: Any, start: int = 0, num: Optional[int] = None) -> List[str]:
        rows = sorted((s, m) for m, s in self._zset(key).items() if self._in(s, low, high))
        rows = rows[start:] if num is None else rows[start : start + num]
        return [m for _s, m in rows]

    def zrevrangebyscore(
        self, key: str, high: Any, low: Any, start: int = 0, num: Optional[int] = None, withscores: bool = False
    ) -> List[Any]:
        rows = sorted(((s, m) for m, s in self._zset(key).items() if self._in(s, low, high)), reverse=True)
        rows = rows[start:] if num is None else rows[start : start + num]
        return [(m, s) for s, m in rows] if withscores else [m for _s, m in rows]

    def zremrangebyscore(self, key: str, low: Any, high: Any) -> int:
        target = self._zset(key)
        gone = [m for m, s in target.items() if self._in(s, low, high)]
        for member in gone:
            del target[member]
        return len(gone)

    def zrem(self, key: str, member: str) -> int:
        return int(self._zset(key).pop(member, None) is not None)

    def pipeline(self, transaction: bool = True) -> 'FakePipeline':
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis: FakeRedis) -> None:
        self.redis, self.queued = redis, []

    def __getattr__(self, name: str) -> Callable[..., 'FakePipeline']:
        def queue(*args: Any, **kwargs: Any) -> 'FakePipeline':
            self.queued.append((name, args, kwargs))
            return self

        return queue

    def execute(self) -> List[Any]:
        return [getattr(self.redis, name)(*args, **kwargs) for name, args, kwargs in self.queued]


class World:
    """The reads and writes the pass makes, with a clock, so several days can be played."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = NOW
        self.marks = DeletionMarks(monkeypatch)
        self.redis = FakeRedis(lambda: self.now.timestamp())
        self.users: Dict[str, Dict[str, Any]] = {}
        self.fresh: Dict[str, Optional[Dict[str, Any]]] = {}
        self.rows: Dict[str, List[DatedConversation]] = {}
        self.enrolled: set[str] = set()
        self.tokens: Dict[str, List[str]] = {}
        self.deleting: set[str] = set()
        self.sent: List[Any] = []
        self.events: List[Tuple[str, str, Dict[str, Any]]] = []
        self.accept: Callable[[str], bool] = lambda event: True
        self.posthog = True
        self.delivered = 1
        self.reads: List[str] = []
        self.on_fresh_read: Optional[Callable[[], None]] = None
        # The server record of capture without a conversation, per account (``capture_since``).
        self.capture: Dict[str, str] = {}
        self.capture_reads: List[Tuple[str, datetime, datetime, datetime]] = []
        # Rows the app does not show (a v3 recording row, say), by account and start.
        self.hidden: set[Tuple[str, datetime]] = set()
        self.seen_rows = 0
        self.add(TEST_UID)

        async def run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
            return fn(*args)

        def pendant_rows(source: str, since: datetime, until: datetime, limit: int) -> List[PendantRow]:
            self.reads.append(f'scan:{source}')
            found = sorted(
                (
                    (row.created_at, uid, row)
                    for uid, rows in self.rows.items()
                    for row in rows
                    if row.source == source and since <= row.created_at < until
                ),
                key=lambda item: (item[0], item[1]),
            )
            return [
                PendantRow(uid, row.created_at, row.last_activity_at, row.client_platform in ('ios', 'android'))
                for _c, uid, row in found[:limit]
            ]

        def time_zones(uids: List[str]) -> Dict[str, Optional[str]]:
            self.reads.append('time_zones')
            return {uid: self.users[uid].get('time_zone') for uid in uids if uid in self.users}

        def user(uid: str) -> Optional[Dict[str, Any]]:
            self.reads.append(f'user:{uid}')
            if self.on_fresh_read is not None:
                self.on_fresh_read()
            return self.fresh[uid] if uid in self.fresh else self.users.get(uid)

        def conversations_from(uid: str, since: Optional[datetime], limit: int) -> List[DatedConversation]:
            self.reads.append(f'from:{uid}')
            rows = sorted(self.rows.get(uid, []), key=lambda row: row.created_at)
            return [row for row in rows if since is None or row.created_at >= since][:limit]

        def conversations_seen(uid: str, since: datetime, until: datetime, limit: int) -> Iterator[SeenConversation]:
            self.reads.append(f'seen:{uid}')
            rows = sorted(self.rows.get(uid, []), key=lambda row: row.created_at)
            for row in [row for row in rows if since <= row.created_at < until][:limit]:
                self.seen_rows += 1
                yield SeenConversation(row.created_at, row.source, (uid, row.created_at) not in self.hidden)

        def newest(uid: str) -> Optional[NewestConversation]:
            self.reads.append(f'newest:{uid}')
            rows = self.rows.get(uid, [])
            return NewestConversation(*max(rows, key=lambda row: row.created_at)[1:]) if rows else None

        def capture_since(uid: str, silent_since: datetime, day_ago: datetime, now: datetime) -> Optional[str]:
            self.capture_reads.append((uid, silent_since, day_ago, now))
            return self.capture.get(uid)

        def dispatch(intent: Any) -> NotificationDispatchOutcome:
            if intent.before_send is not None and not intent.before_send():
                return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=0)
            self.sent.append(intent)
            return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=self.delivered)

        def emit(*, uid: str, event: str, properties: Any) -> bool:
            accepted = self.accept(event)
            if accepted:
                self.events.append((uid, event, dict(properties)))
            return accepted

        class _Client:
            pass

        # One fake Redis for the three claims modules, as in production.
        monkeypatch.setattr(redis_db, 'r', self.redis, raising=False)
        monkeypatch.setattr(push, 'run_blocking', run_blocking)
        monkeypatch.setattr(push.skip_db, 'get_pendant_rows', pendant_rows)
        monkeypatch.setattr(push.skip_db, 'get_time_zones', time_zones)
        self.app_active: Dict[str, datetime] = {}
        monkeypatch.setattr(push.skip_db, 'get_mobile_app_last_active', lambda uid: self.app_active.get(uid))
        monkeypatch.setattr(push.notification_db, 'get_silent_device_user', user)
        monkeypatch.setattr(push.notification_db, 'get_conversations_from', conversations_from)
        monkeypatch.setattr(push.notification_db, 'get_newest_conversation', newest)
        monkeypatch.setattr(push.notification_db, 'iter_conversations_seen', conversations_seen)
        monkeypatch.setattr(push.notification_db, 'recording_relayed_by_phone_app', lambda uid, rid: False)
        monkeypatch.setattr(push.notification_db, 'capture_since', capture_since)
        monkeypatch.setattr(push.notification_db, 'get_all_tokens', lambda uid, **_k: list(self.tokens.get(uid, [])))
        monkeypatch.setattr(push, 'account_deletion_blocks_user_work', lambda uid: uid in self.deleting)
        monkeypatch.setattr(push, 'dispatch_notification', dispatch)
        monkeypatch.setattr(push, 'emit_product_event', emit)
        monkeypatch.setattr(push, 'get_server_posthog_client', lambda event='': _Client() if self.posthog else None)
        monkeypatch.setattr(
            push.omi_flags, 'resolve', lambda key, uid: Resolved(uid in self.enrolled) if key == push.FLAG_KEY else None
        )
        monkeypatch.setenv(push.MODE_ENV, 'on')
        monkeypatch.delenv(first_week.MODE_ENV, raising=False)

        # The 24 to 72 h pass over the same accounts, conversations, tokens, Redis and transport.
        monkeypatch.setattr(old_push, 'run_blocking', run_blocking)
        monkeypatch.setattr(
            old_push.notification_db,
            'get_paid_plan_users',
            lambda limit: [(uid, u) for uid, u in self.users.items() if 'subscription' in u],
        )
        monkeypatch.setattr(old_push, 'account_deletion_blocks_user_work', lambda uid: uid in self.deleting)
        monkeypatch.setattr(old_push, 'dispatch_notification', dispatch)
        monkeypatch.setenv(old_push.MODE_ENV, 'on')

    def add(
        self,
        uid: str,
        silent_hours: float = 30,
        first_days_ago: int = 30,
        enrolled: bool = True,
        paid: bool = False,
        time_zone: str = 'America/Los_Angeles',
    ) -> None:
        """An owner whose first pendant conversation ended ``first_days_ago`` days ago and whose
        last one ended ``silent_hours`` ago."""
        user: Dict[str, Any] = {'time_zone': time_zone, 'fcm_token': 'legacy'}
        if paid:
            period_end = int((self.now + timedelta(days=20)).timestamp())
            user['subscription'] = {'plan': 'unlimited_v2', 'status': 'active', 'current_period_end': period_end}
        self.users[uid] = user
        self.rows[uid] = [
            _row(self.now - timedelta(days=first_days_ago)),
            _row(self.now - timedelta(hours=silent_hours), minutes=10),
        ]
        self.tokens[uid] = [f'token-{uid}']
        if enrolled:
            self.enrolled.add(uid)

    def run(self, at: Optional[datetime] = None) -> Any:
        if at is not None:
            self.now = at
        return asyncio.run(push.run_skip_day_silence_push(self.now))

    def tick(self, at: datetime) -> Tuple[Any, Any]:
        """One job tick: the 24 to 72 h pass, then this one, as ``_run_push_passes`` orders them."""
        self.now = at
        return asyncio.run(old_push.run_silent_device_push(at)), asyncio.run(push.run_skip_day_silence_push(at))

    def exposures(self) -> List[Tuple[str, str]]:
        return [(uid, p['$feature_flag_response']) for uid, event, p in self.events if event == push.EXPOSURE_EVENT]

    def claim_keys(self) -> List[str]:
        """The experiment's claims: every key but the index's, what passes keep beside it and the dry run's."""
        index = {'skip_day_silence_push:wearers', 'skip_day_silence_push:cursor', 'skip_day_silence_push:heartbeat'}
        beside = tuple(f'skip_day_silence_push:{name}:' for name in ('tz', 'first', 'refused', 'dry_run'))
        return [
            key for key in self.redis.keys('skip_day_silence_push:*') if key not in index and not key.startswith(beside)
        ]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


def _local(day: int, hour: int, minute: int = 5) -> datetime:
    """``hour`` o'clock in Los Angeles on December ``day``, 2026."""
    return LA.localize(datetime(2026, 12, day, hour, minute)).astimezone(timezone.utc)


# ------------------------------------------------------------------ the switch


@pytest.mark.parametrize(
    'value, expected',
    [(None, 'off'), ('', 'off'), ('off', 'off'), ('true', 'off'), ('1', 'off'), ('dry_run', 'dry_run'), (' ON ', 'on')],
)
def test_switch_is_off_unless_it_names_a_mode(monkeypatch: pytest.MonkeyPatch, value: Optional[str], expected: str):
    if value is None:
        monkeypatch.delenv(push.MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(push.MODE_ENV, value)
    assert push.mode() == expected


def test_off_reads_nothing_and_writes_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(push.MODE_ENV)
    assert world.run() is None
    assert world.reads == [] and world.sent == [] and world.events == [] and world.redis.data == {}


def test_dry_run_logs_who_would_be_due_and_writes_only_its_index_and_de_dup(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog
):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.add(CONTROL_UID, enrolled=False, paid=True)
    world.enrolled.clear()  # no rule in the flag store: a dry run still sizes everyone
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.WOULD_SEND] == 2
    assert world.sent == [] and world.events == [] and world.claim_keys() == []
    assert world.redis.keys('skip_day_silence_push:dry_run:*') == sorted(
        f'skip_day_silence_push:dry_run:{uid}:2026-12-02' for uid in (CONTROL_UID, TEST_UID)
    )
    assert world.redis.keys('users:*') == []
    assert (
        f'skip_day_silence_push dry_run would_send uid={TEST_UID} silent_day=1 arm=test enrolled=False paid=False'
        in caplog.text
    )
    assert (
        f'skip_day_silence_push dry_run would_send uid={CONTROL_UID} silent_day=1 arm=control enrolled=False paid=True'
        in caplog.text
    )
    assert (
        'skip_day_silence_push pass mode=dry_run complete=True wearers=2 in_hour=2 due=2 '
        'connected_no_conversation=0 sent=0' in caplog.text
    )


def test_dry_run_counts_each_due_moment_once_per_local_day(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    assert world.run()[push.WOULD_SEND] == 1
    world.reads.clear()
    assert world.run(NOW + timedelta(minutes=15))[push.WOULD_SEND_REPEAT] == 1
    # Counted already: none of the account's conversations is read again that day.
    assert [read for read in world.reads if read.startswith(('newest:', 'from:'))] == []
    assert world.run(NOW + timedelta(days=1))[push.WOULD_SEND] == 1


def test_on_without_posthog_runs_nothing(world: World, caplog):
    world.posthog = False
    with caplog.at_level(logging.ERROR):
        outcomes = world.run()
    assert outcomes == {'posthog_unconfigured': 1}
    assert world.reads == [] and world.sent == []
    assert 'skip_day_silence_push pass mode=on skipped reason=posthog_unconfigured' in caplog.text


# ------------------------------------------------------------------ the wearer index


def test_the_index_reads_pendant_rows_a_day_behind_the_clock(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.add('uid-recent')
    world.rows['uid-recent'].append(_row(NOW - timedelta(hours=2)))
    world.add('uid-phone')
    world.rows['uid-phone'] = [_row(NOW - timedelta(hours=30), source='phone')]
    world.add('uid-unproven')
    world.rows['uid-unproven'] = [_row(NOW - timedelta(hours=30), platform=None)]
    world.run()
    # Rows from the last 24 hours wait for a later pass; phone-mic and unproven rows never index an account.
    index = world.redis.zrevrangebyscore('skip_day_silence_push:wearers', '+inf', '-inf', withscores=True)
    assert {uid for uid, _score in index} == {TEST_UID, 'uid-recent'}
    assert dict(index)['uid-recent'] == (NOW - timedelta(hours=30)).timestamp()
    assert float(world.redis.get('skip_day_silence_push:cursor')) == (NOW - push.INDEX_LAG).timestamp()
    assert set(read for read in world.reads if read.startswith('scan:')) == {'scan:omi', 'scan:friend'}


def test_no_account_is_looked_at_until_the_index_caught_up(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(push, 'INDEX_PAGE_ROWS', 1)
    monkeypatch.setattr(push, 'INDEX_PAGES_PER_PASS', 1)
    assert world.run()[push.INDEX_CATCHING_UP] == 1
    assert world.sent == [] and world.events == []
    assert world.run(NOW + timedelta(minutes=15))[push.INDEX_CATCHING_UP] == 1
    # Two rows, one page each, then caught up.
    assert world.run(NOW + timedelta(minutes=30))[push.SENT] == 1


def test_the_index_forgets_accounts_that_wore_it_over_a_week_ago(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.run()
    assert world.redis.zscore('skip_day_silence_push:wearers', TEST_UID) is not None
    outcomes = world.run(NOW + timedelta(days=8))
    assert world.redis.zscore('skip_day_silence_push:wearers', TEST_UID) is None
    assert push.WOULD_SEND not in outcomes


def test_time_zones_are_read_once_a_day(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.run()
    world.run(NOW + timedelta(minutes=15))
    assert world.reads.count('time_zones') == 1
    world.run(NOW + timedelta(days=1, minutes=1))
    assert world.reads.count('time_zones') == 2


def test_the_first_pendant_conversation_is_read_once_and_kept(world: World):
    world.run()
    first_reads = [read for read in world.reads if read == f'from:{TEST_UID}']
    assert world.redis.get(f'skip_day_silence_push:first:{TEST_UID}') == str(
        int((NOW - timedelta(days=30)).timestamp())
    )
    world.reads.clear()
    world.run(NOW + timedelta(days=1))
    assert first_reads and f'from:{TEST_UID}' not in world.reads
    assert world.redis.ttl(f'skip_day_silence_push:first:{TEST_UID}') == 29 * 24 * 3600


def test_a_refusal_that_holds_all_hour_is_read_once_a_local_day(world: World):
    world.capture = {TEST_UID: 'upload_unfinished'}
    for minutes in (0, 15, 30, 45):
        assert world.run(NOW + timedelta(minutes=minutes))['connected_upload_unfinished'] == 1
    assert len(world.capture_reads) == 1
    assert world.redis.get(f'skip_day_silence_push:refused:{TEST_UID}:2026-12-02') == 'connected_upload_unfinished'
    world.capture = {}
    assert world.run(NOW + timedelta(days=1))[push.SENT] == 1
    assert len(world.capture_reads) == 2


def test_recorded_recently_is_read_again_on_the_next_tick(world: World):
    world.add(TEST_UID, silent_hours=23.9)
    assert world.run()['recorded_recently'] == 1
    assert world.redis.keys('skip_day_silence_push:refused:*') == []
    assert world.run(NOW + timedelta(minutes=15))[push.SENT] == 1


def test_advance_index_keeps_each_accounts_latest_end(world: World):
    # The fake's ZADD takes no GT flag (Redis 6.2+): the module compares the ends itself.
    push.claims.advance_index({'a': 200, 'b': 100}, 10.0, 0)
    push.claims.advance_index({'a': 150, 'b': 300}, 20.0, 0)
    assert push.claims.wearers(0, 10) == {'b': 300, 'a': 200}
    assert push.claims.index_cursor() == 20.0
    push.claims.advance_index({}, 30.0, 250)
    assert push.claims.wearers(0, 10) == {'b': 300}
    assert push.claims.wearer_end('a') is None


# ------------------------------------------------------------------ the arms


def test_arms_are_stable_halves_independent_of_the_first_week_arm():
    uids = [f'account-{n}' for n in range(4000)]
    arms = [push.arm_for(uid) for uid in uids]
    assert arms == [push.arm_for(uid) for uid in uids]
    assert 0.46 < arms.count(push.TEST) / len(arms) < 0.54
    same = sum(push.arm_for(uid) == first_week.arm_for(uid) for uid in uids)
    assert 0.46 < same / len(uids) < 0.54


def test_an_account_the_rule_does_not_enroll_is_left_alone(world: World):
    world.enrolled.clear()
    assert world.run()['not_enrolled'] == 1
    assert world.sent == [] and world.events == [] and world.claim_keys() == []
    assert push.arm(TEST_UID) is None


def test_a_closed_tests_winner_goes_to_every_enrolled_account(monkeypatch):
    for variant, wanted in ((push.TEST, push.TEST), (None, push.CONTROL), ('typo', push.CONTROL)):
        monkeypatch.setattr(push.omi_flags, 'resolve', lambda key, uid, v=variant: Resolved(True, variant=v))
        assert push.arm(CONTROL_UID) == wanted


def test_test_arm_gets_the_first_week_push_word_for_word(world: World, caplog):
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.SENT] == 1
    (intent,) = world.sent
    assert intent.user_id == TEST_UID and intent.source == 'skip_day_silence_push'
    assert intent.title == 'Omi heard nothing yesterday' == first_week.PUSH_TITLE
    assert intent.body == "Put it on today. Tap to check it's connected." == first_week.PUSH_BODY
    assert intent.kind is NotificationKind.SILENT_DEVICE
    assert dict(intent.data) == {'type': 'silent_device', 'navigate_to': '/settings/device'}
    assert world.exposures() == [(TEST_UID, 'test')]
    # The 24 to 72 h push's 7-day gap starts now.
    assert world.redis.ttl(f'users:{TEST_UID}:silent_device_push') == int(push.OLD_PUSH_GAP.total_seconds())
    assert f'skip_day_silence_push sent uid={TEST_UID} silent_day=1' in caplog.text
    assert (
        'skip_day_silence_push pass mode=on complete=True wearers=1 in_hour=1 due=1 connected_no_conversation=0 '
        'sent=1' in caplog.text
    )


def test_control_arm_sends_nothing_but_is_counted(world: World, caplog):
    world.add(CONTROL_UID)
    before = push.DUE_TOTAL.labels(arm='control')._value.get()
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.CONTROL_DUE] == 1 and outcomes[push.SENT] == 1
    assert [intent.user_id for intent in world.sent] == [TEST_UID]
    assert sorted(world.exposures()) == sorted([(TEST_UID, 'test'), (CONTROL_UID, 'control')])
    assert push.DUE_TOTAL.labels(arm='control')._value.get() == before + 1
    # The same claims as the test arm, and no hold on the 24 to 72 h push.
    assert world.redis.exists(f'skip_day_silence_push:today:{CONTROL_UID}')
    assert world.redis.get('skip_day_silence_push:day:2026-12-02') == '2'
    assert not world.redis.exists(f'users:{CONTROL_UID}:silent_device_push')
    assert f'skip_day_silence_push would_send uid={CONTROL_UID} silent_day=1 arm=control' in caplog.text


def test_exposure_names_the_flag_the_arm_and_the_silent_day(world: World):
    world.users[TEST_UID]['subscription'] = {
        'plan': 'unlimited_v2',
        'status': 'active',
        'current_period_end': int((NOW + timedelta(days=5)).timestamp()),
    }
    world.run()
    ((uid, event, properties),) = world.events
    assert (uid, event) == (TEST_UID, '$feature_flag_called')
    assert properties == {
        '$feature_flag': 'skip-day-silence-push',
        '$feature_flag_response': 'test',
        '$feature/skip-day-silence-push': 'test',
        'silent_day': 1,
        'due_index': 1,
        'first_due': True,
        'paid_plan': True,
        'push_tokens': 1,
    }


def test_an_exposure_posthog_did_not_take_sends_nothing(world: World):
    world.accept = lambda event: event != push.EXPOSURE_EVENT
    assert world.run()[push.EXPOSURE_NOT_ACCEPTED] == 1
    assert world.sent == [] and not world.redis.exists(f'users:{TEST_UID}:silent_device_push')
    assert push.claims.pending_dues(TEST_UID) == {}


# ------------------------------------------------------------------ the silence


def test_silent_days_one_to_three_then_nothing_until_it_records_again(world: World):
    world.add(TEST_UID, silent_hours=30)
    days = [world.run(NOW + timedelta(days=n)) for n in range(5)]
    assert [day[push.SENT] for day in days] == [1, 1, 1, 0, 0]
    assert days[3]['silent_too_long'] == 1
    assert [p['silent_day'] for _u, e, p in world.events if e == push.EXPOSURE_EVENT] == [1, 2, 3]
    # It records again on day 5 at 11:05 and goes quiet: a new silence, from silent day 1 two days later.
    world.rows[TEST_UID].append(_row(NOW + timedelta(days=4, hours=1), minutes=30))
    assert world.run(NOW + timedelta(days=5))['recorded_recently'] == 1
    again = world.run(NOW + timedelta(days=6))
    assert again[push.SENT] == 1
    exposures = [p for _u, e, p in world.events if e == push.EXPOSURE_EVENT]
    assert exposures[-1]['silent_day'] == 1 and exposures[-1]['due_index'] == 4 and not exposures[-1]['first_due']


@pytest.mark.parametrize('silent_hours, outcome', [(23.9, 'recorded_recently'), (24.1, push.SENT)])
def test_silence_is_twenty_four_hours_since_the_last_pendant_conversation_ended(
    world: World, silent_hours: float, outcome: str
):
    world.add(TEST_UID, silent_hours=silent_hours)
    assert world.run()[outcome] == 1


@pytest.mark.parametrize(
    'ended, now, day',
    [
        (_local(1, 9), _local(2, 10), 1),  # 25 hours
        (_local(1, 10, 30), _local(2, 10, 45), 1),  # silent from 10:30 today
        (_local(1, 11), _local(2, 10), 0),  # silent from 11:00 today: tomorrow is day 1
        (_local(1, 11), _local(3, 10), 1),
        (_local(1, 20), _local(5, 10), 3),
        (_local(1, 20), _local(6, 10), 4),
        # Across the end of daylight saving time (Nov 1 2026 in Los Angeles): 26 hours, still day 1.
        (
            LA.localize(datetime(2026, 10, 31, 9)).astimezone(timezone.utc),
            LA.localize(datetime(2026, 11, 1, 10, 5)).astimezone(timezone.utc),
            1,
        ),
    ],
)
def test_silent_day_counts_local_ten_o_clock_hours(ended: datetime, now: datetime, day: int):
    assert push.silent_day(ended, now, LA) == day


def test_a_phone_conversation_does_not_end_the_silence(world: World):
    world.rows[TEST_UID].append(_row(NOW - timedelta(hours=2), source='phone', platform='ios'))
    assert world.run()[push.SENT] == 1


def test_any_pendant_conversation_ends_the_silence_proven_or_not(world: World):
    world.rows[TEST_UID].append(_row(NOW - timedelta(hours=2), platform=None))
    assert world.run()['recorded_recently'] == 1
    assert world.sent == [] and world.events == []


def test_a_pendant_conversation_behind_a_newer_phone_one_is_seen(world: World):
    world.rows[TEST_UID] += [_row(NOW - timedelta(hours=10)), _row(NOW - timedelta(hours=1), source='desktop')]
    assert world.run()['recorded_recently'] == 1


def test_too_many_other_conversations_to_see_behind_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(push, 'RECENT_ROWS', 3)
    world.rows[TEST_UID] += [_row(NOW - timedelta(hours=h), source='desktop') for h in (1, 2, 3)]
    assert world.run()['history_truncated'] == 1
    assert world.sent == []


# ------------------------------------------------------------------ past week one


@pytest.mark.parametrize(
    'first_days_ago, outcome',
    [(7, 'first_week'), (8, 'first_week'), (14, 'first_week'), (15, push.SENT), (90, push.SENT)],
)
def test_the_first_week_rules_days_and_its_day_14_outcome_belong_to_it(world: World, first_days_ago: int, outcome: str):
    world.add(TEST_UID, first_days_ago=first_days_ago)
    world.users[TEST_UID]['signup_platform_at'] = NOW - timedelta(days=first_days_ago + 1)
    assert world.run()[outcome] == 1
    # The first-week rule's own reading of the same account: inside its window (its week or the
    # 14 days its outcome counts) exactly where this rule is not due.
    refusal, _first = first_week.week_refusal(TEST_UID, world.users[TEST_UID], NOW)
    assert (refusal not in (first_week.PAST_WINDOW, 'outside_lookback')) == (outcome == 'first_week')


def test_an_account_with_no_proven_first_pendant_conversation_gets_nothing(world: World):
    world.rows[TEST_UID][0] = _row(NOW - timedelta(days=30), platform=None)
    world.rows[TEST_UID][1] = _row(NOW - timedelta(hours=30), platform=None)
    # Indexed by an earlier proven row the scan read, but no first pendant conversation is proven.
    push.claims.advance_index({TEST_UID: int((NOW - timedelta(hours=30)).timestamp())}, 0.0, 0)
    assert world.run()['no_pendant_conversation'] == 1


# ------------------------------------------------------------------ the safety rules


@pytest.mark.parametrize('hour', [0, 7, 9, 11, 21, 22, 23])
def test_nothing_outside_the_ten_o_clock_hour(world: World, hour: int):
    world.add(TEST_UID, silent_hours=40)
    at = LA.localize(datetime(2026, 12, 2, hour, 30)).astimezone(timezone.utc)
    assert world.run(at)['not_send_hour'] == 1
    assert world.sent == [] and not any(read.startswith('newest:') for read in world.reads)


@pytest.mark.parametrize('time_zone', ['', 'Mars/Olympus'])
def test_no_usable_time_zone_gets_nothing(world: World, time_zone: Any):
    world.users[TEST_UID]['time_zone'] = time_zone
    assert world.run()['time_zone_unknown'] == 1
    assert world.sent == []


def test_notifications_off_gets_nothing_and_is_not_exposed(world: World):
    world.users[TEST_UID]['notifications_enabled'] = False
    assert world.run()['notifications_off'] == 1
    assert world.sent == [] and world.events == [] and world.claim_keys() == []


def test_account_deletion_marker_blocks_it(world: World):
    world.deleting.add(TEST_UID)
    assert world.run()['account_deletion'] == 1
    assert world.sent == [] and world.events == []


def test_no_push_token_gets_nothing(world: World):
    world.tokens[TEST_UID] = []
    assert world.run()['no_push_token'] == 1
    assert world.sent == [] and world.events == []


def test_the_account_is_read_again_before_the_due_moment(world: World):
    reads = {'n': 0}

    def flip() -> None:
        reads['n'] += 1
        if reads['n'] == 2:
            world.fresh[TEST_UID] = {'time_zone': 'America/Los_Angeles', 'notifications_enabled': False}

    world.on_fresh_read = flip
    assert world.run()['notifications_off'] == 1
    assert world.sent == [] and world.events == [] and world.claim_keys() == []


def test_a_pendant_conversation_during_the_pass_stops_it(world: World, monkeypatch: pytest.MonkeyPatch):
    real = push.notification_db.get_newest_conversation
    calls = {'n': 0}

    def newest(uid: str) -> Any:
        calls['n'] += 1
        if calls['n'] == 2:
            world.rows[uid].append(_row(NOW))
        return real(uid)

    monkeypatch.setattr(push.notification_db, 'get_newest_conversation', newest)
    assert world.run()['recorded_recently'] == 1
    assert world.sent == []


def test_a_pass_past_its_cutoff_takes_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(push._PassClock, 'admission_time', lambda _self: None)
    assert world.run()[push.PAST_CUTOFF] == 1
    assert world.sent == [] and world.events == [] and world.claim_keys() == []


def test_the_daily_cap_counts_both_arms_and_stops_the_pass(world: World, monkeypatch: pytest.MonkeyPatch):
    world.add(CONTROL_UID)
    _write_rule(monkeypatch, daily_cap=1)
    outcomes = world.run()
    assert outcomes[push.SENT] + outcomes[push.CONTROL_DUE] == 1 and outcomes[push.DAILY_CAP] == 1
    assert len(world.exposures()) == 1
    outcomes = world.run(NOW + timedelta(minutes=15))
    assert outcomes['daily_cap_reached'] == 1 and push.WOULD_SEND not in outcomes


def test_the_cap_and_the_streak():
    assert push.MAX_DUE_PER_DAY == 2000 and push.MAX_SILENT_DAYS == 3


def test_a_push_no_device_took_still_spends_the_day(world: World):
    world.delivered = 0
    assert world.run()[push.NOT_DELIVERED] == 1
    assert world.run(NOW + timedelta(minutes=15))['already_today'] == 1


def test_one_failing_account_does_not_stop_the_others(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    world.add(CONTROL_UID)
    real = push.notification_db.get_newest_conversation

    def newest(uid: str) -> Any:
        if uid == CONTROL_UID:
            raise RuntimeError('firestore down')
        return real(uid)

    monkeypatch.setattr(push.notification_db, 'get_newest_conversation', newest)
    with caplog.at_level(logging.ERROR):
        outcomes = world.run()
    assert outcomes['error'] == 1 and outcomes[push.SENT] == 1
    assert f'skip_day_silence_push failed uid={CONTROL_UID} error_type=RuntimeError' in caplog.text


def test_same_hour_gap_and_tap_target_as_the_other_silence_pushes():
    assert push.SEND_LOCAL_HOUR == old_push.SEND_LOCAL_HOUR == first_week.SEND_LOCAL_HOUR
    assert push.OLD_PUSH_GAP == old_push.MIN_GAP == first_week.OLD_PUSH_GAP
    assert push.PUSH_DATA == old_push.PUSH_DATA
    assert push.ARM_HASH_KEY != first_week.ARM_HASH_KEY and push.FLAG_KEY != first_week.FLAG_KEY


# ------------------------------------------------------------------ one silence push a day


def test_the_rule_owns_a_test_arm_account_it_serves_today(world: World, monkeypatch: pytest.MonkeyPatch):
    world.run(NOW - timedelta(minutes=15))  # the previous tick, 09:50: the index, nobody due yet
    assert push.handles(TEST_UID, NOW) is True
    world.add(CONTROL_UID)
    world.run(NOW - timedelta(minutes=14))
    assert push.handles(CONTROL_UID, NOW) is False
    # Silent day 4: not this rule's.
    world.run(NOW + timedelta(days=3) - timedelta(minutes=15))
    assert push.handles(TEST_UID, NOW + timedelta(days=3)) is False
    # Taken by this rule today: owned whatever else is read, a stale heartbeat included.
    world.run(NOW)
    world.rows[TEST_UID].append(_row(NOW))
    assert push.handles(TEST_UID, NOW + timedelta(hours=1)) is True
    for value in ('dry_run', 'off'):
        monkeypatch.setenv(push.MODE_ENV, value)
        assert push.handles(TEST_UID, NOW) is False


def test_the_24h_push_skips_a_test_arm_account_and_keeps_the_control_arm(world: World):
    world.add(TEST_UID, paid=True)
    world.add(CONTROL_UID, paid=True)
    world.run(NOW - timedelta(minutes=15))  # the previous tick
    old, new = world.tick(NOW)
    assert old['skip_day_rule'] == 1 and old[old_push.SENT] == 1
    assert new[push.SENT] == 1 and new[push.CONTROL_DUE] == 1
    assert sorted((intent.user_id, intent.source) for intent in world.sent) == sorted(
        [(CONTROL_UID, 'silent_device_push'), (TEST_UID, 'skip_day_silence_push')]
    )
    # The next day: the control account is inside the 24 to 72 h push's 7 days, the test one gets day 2.
    old, new = world.tick(NOW + timedelta(days=1))
    assert old[old_push.SENT] == 0 and new[push.SENT] == 1
    assert [intent.source for intent in world.sent].count('silent_device_push') == 1


def test_a_pass_still_catching_up_leaves_the_24h_push_alone(world: World, monkeypatch: pytest.MonkeyPatch):
    """The review's probe: the index's cursor pushed back 3 days, so this rule reaches nobody."""
    world.add(TEST_UID, paid=True)
    world.run(NOW - timedelta(minutes=15))
    monkeypatch.setattr(push, 'INDEX_PAGE_ROWS', 1)
    monkeypatch.setattr(push, 'INDEX_PAGES_PER_PASS', 1)
    world.redis.set('skip_day_silence_push:cursor', repr((NOW - timedelta(days=4)).timestamp()))
    world.redis.delete('skip_day_silence_push:heartbeat')
    assert world.run(NOW - timedelta(minutes=1))[push.INDEX_CATCHING_UP] == 1
    assert world.redis.get('skip_day_silence_push:heartbeat') is None
    assert push.handles(TEST_UID, NOW) is False
    old, new = world.tick(NOW)
    assert old['skip_day_rule'] == 0 and old[old_push.SENT] == 1 and new[push.INDEX_CATCHING_UP] == 1
    assert [intent.source for intent in world.sent] == ['silent_device_push']


def test_without_a_pass_in_the_last_20_minutes_the_24h_push_is_left_alone(world: World):
    world.run(NOW - timedelta(minutes=15))
    assert push.handles(TEST_UID, NOW) is True
    assert push.handles(TEST_UID, NOW - timedelta(minutes=15) + push.HEARTBEAT_FRESH) is True
    assert push.handles(TEST_UID, NOW - timedelta(minutes=14) + push.HEARTBEAT_FRESH) is False


@pytest.mark.parametrize('cut', ['wearers', 'budget', 'cutoff'])
def test_a_pass_that_left_accounts_out_leaves_the_24h_push_alone(
    world: World, monkeypatch: pytest.MonkeyPatch, cut: str, caplog
):
    world.add(CONTROL_UID)
    world.run(NOW - timedelta(minutes=30))  # a complete pass: the index and a heartbeat
    world.redis.delete('skip_day_silence_push:heartbeat')
    if cut == 'wearers':
        monkeypatch.setattr(push, 'MAX_WEARERS_PER_PASS', 1)
    elif cut == 'budget':
        monkeypatch.setattr(push, 'PASS_BUDGET_SECONDS', 0.0)
    else:
        monkeypatch.setattr(push._PassClock, 'admission_time', lambda _self: None)
    with caplog.at_level(logging.INFO):
        world.run(NOW - timedelta(minutes=4))  # 10:01, the hour's first tick
    assert 'complete=False' in caplog.text
    assert world.redis.get('skip_day_silence_push:heartbeat') is None
    assert push.handles(TEST_UID, NOW) is False


def test_only_an_account_whose_cached_time_zone_is_in_its_ten_o_clock_hour_is_owned(world: World):
    world.run(NOW - timedelta(minutes=15))
    push.claims.cache_time_zones({TEST_UID: 'Asia/Tokyo'})
    assert push.handles(TEST_UID, NOW) is False
    push.claims.cache_time_zones({TEST_UID: 'America/Los_Angeles'})
    assert push.handles(TEST_UID, NOW) is True


def test_no_second_silence_push_on_a_day_another_one_went(world: World):
    # The 24 to 72 h push went at this 10:00, before the rule could hold it back.
    world.redis.set(f'users:{TEST_UID}:silent_device_push', '1', ex=int(old_push.MIN_GAP.total_seconds()) - 60)
    outcomes = world.run()
    assert outcomes[push.OTHER_PUSH_SENT_TODAY] == 1 and world.sent == []
    # Still a due moment: the arms stay comparable.
    assert world.exposures() == [(TEST_UID, 'test')]
    # One sent a day earlier does not stop today's.
    world.add(TEST_UID, silent_hours=54)
    world.redis.set(
        f'users:{TEST_UID}:silent_device_push', '1', ex=int((old_push.MIN_GAP - timedelta(days=1)).total_seconds())
    )
    assert world.run(NOW + timedelta(days=1))[push.SENT] == 1


def test_no_push_on_a_day_the_first_week_push_went(world: World):
    world.redis.set(f'first_week_silence_push:today:{TEST_UID}', '1', ex=3600)
    assert world.run()[push.OTHER_PUSH_SENT_TODAY] == 1 and world.sent == []


# ------------------------------------------------------------------ outcomes


def _events(world: World, name: str) -> List[Dict[str, Any]]:
    return [properties for _uid, event, properties in world.events if event == name]


def test_the_24h_outcome_is_read_a_day_after_its_window_with_a_visible_conversation_first(world: World):
    world.add(CONTROL_UID)
    world.run()
    world.rows[TEST_UID].append(_row(NOW + timedelta(hours=3)))
    # A phone conversation is not the pendant.
    world.rows[CONTROL_UID].append(_row(NOW + timedelta(hours=3), source='phone'))
    world.run(NOW + timedelta(days=1, minutes=5))
    assert [e for _u, e, _p in world.events if e == push.DAY_RECORDED_EVENT] == []
    # An offline upload lands the next day with a pendant conversation from inside the window.
    world.rows[CONTROL_UID].append(_row(NOW + timedelta(hours=20), minutes=30))
    world.run(NOW + timedelta(days=2))
    reported = {uid: p for uid, event, p in world.events if event == push.DAY_RECORDED_EVENT}
    assert reported[TEST_UID] == {
        '$feature/skip-day-silence-push': 'test',
        'visible_conversation_within_24h': True,
        'recorded_within_24h': True,
        'rows_truncated': False,
        'silent_day': 1,
        'due_index': 1,
        'first_due': True,
    }
    assert reported[CONTROL_UID]['recorded_within_24h'] is True
    world.run(NOW + timedelta(days=3))
    assert len([1 for uid, event, _p in world.events if uid == TEST_UID and event == push.DAY_RECORDED_EVENT]) == 1


def test_a_hidden_recording_row_counts_as_recorded_but_not_as_a_visible_conversation(world: World):
    world.run()
    world.rows[TEST_UID].append(_row(NOW + timedelta(hours=3)))
    world.hidden.add((TEST_UID, NOW + timedelta(hours=3)))
    world.run(NOW + timedelta(days=2))
    (reported,) = _events(world, push.DAY_RECORDED_EVENT)
    assert reported['recorded_within_24h'] is True and reported['visible_conversation_within_24h'] is False
    assert reported['rows_truncated'] is False


def test_the_24h_read_stops_at_the_first_visible_pendant_conversation(world: World):
    world.run()
    for hours in (1, 2, 3, 4):
        world.rows[TEST_UID].append(_row(NOW + timedelta(hours=hours), source='omi' if hours > 1 else 'desktop'))
    world.hidden.add((TEST_UID, NOW + timedelta(hours=2)))
    world.seen_rows = 0
    world.run(NOW + timedelta(days=2))
    (reported,) = _events(world, push.DAY_RECORDED_EVENT)
    assert reported['visible_conversation_within_24h'] is True
    # The desktop row, the hidden pendant row, then the visible one: nothing after it is read.
    assert world.seen_rows == 3


def test_a_24h_read_cut_before_a_visible_conversation_is_flagged(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(push, 'OUTCOME_SEEN_ROWS', 2)
    world.run()
    for hours in (1, 2, 3):
        world.rows[TEST_UID].append(_row(NOW + timedelta(hours=hours)))
        if hours < 3:
            world.hidden.add((TEST_UID, NOW + timedelta(hours=hours)))
    world.run(NOW + timedelta(days=2))
    (reported,) = _events(world, push.DAY_RECORDED_EVENT)
    assert reported['visible_conversation_within_24h'] is False and reported['rows_truncated'] is True


def test_an_outcome_posthog_did_not_take_is_kept_for_a_later_pass(world: World):
    world.add(CONTROL_UID)
    world.run()
    world.accept = lambda event: event != push.DAY_RECORDED_EVENT
    world.run(NOW + timedelta(days=2))
    assert len(push.claims.pending_dues(CONTROL_UID)) == 2
    world.accept = lambda event: True
    world.run(NOW + timedelta(days=2, hours=1, minutes=1))
    assert len([p for u, e, p in world.events if u == CONTROL_UID and e == push.DAY_RECORDED_EVENT]) == 1


def test_a_day_after_the_seven_days_reports_the_days_worn_and_the_guard(world: World):
    world.add(CONTROL_UID)
    world.run()
    # Pendant conversations on days 1 (twice) and 4; a phone one on day 2 does not count.
    for hours, source in ((3, 'omi'), (5, 'omi'), (50, 'phone'), (75, 'omi')):
        world.rows[CONTROL_UID].append(_row(NOW + timedelta(hours=hours), source=source))
    world.tokens[CONTROL_UID] = []  # every token invalidated since
    # First due on silent day 1: silent days 2 and 3 could still bring a push, so the guard counts
    # from 24 hours after silent day 3's due moment.
    world.app_active[CONTROL_UID] = NOW + timedelta(days=2, hours=20)
    world.app_active[TEST_UID] = NOW + timedelta(days=3, hours=1)
    world.run(NOW + timedelta(days=7, minutes=5))
    assert _events(world, push.RECORDING_DAYS_EVENT) == []
    world.run(NOW + timedelta(days=8))
    (properties,) = [p for u, e, p in world.events if u == CONTROL_UID and e == push.RECORDING_DAYS_EVENT]
    assert properties == {
        '$feature/skip-day-silence-push': 'control',
        'days_with_pendant_conversation': 2,
        'rows_truncated': False,
        'push_tokens_at_first_due': 1,
        'push_tokens': 0,
        'notifications_enabled': True,
        'mobile_app_active_after_first_silence': False,
    }
    (test,) = [p for u, e, p in world.events if u == TEST_UID and e == push.RECORDING_DAYS_EVENT]
    assert test['mobile_app_active_after_first_silence'] is True and test['push_tokens'] == 1
    world.run(NOW + timedelta(days=9))
    assert len([1 for u, e, _p in world.events if u == CONTROL_UID and e == push.RECORDING_DAYS_EVENT]) == 1


@pytest.mark.parametrize('silent_hours, first_silent_day', [(30, 1), (54, 2), (78, 3)])
def test_the_uninstall_guard_counts_from_a_day_after_the_first_silences_last_due_moment(
    world: World, silent_hours: int, first_silent_day: int
):
    world.add(TEST_UID, silent_hours=silent_hours)
    world.run()
    ((_uid, _event, exposure),) = world.events
    assert exposure['silent_day'] == first_silent_day
    assert push.claims.follow(TEST_UID) == push.claims.Follow(int(NOW.timestamp()), 1, first_silent_day)
    last_due = NOW + timedelta(days=push.MAX_SILENT_DAYS - first_silent_day)
    world.app_active[TEST_UID] = last_due + timedelta(hours=23)
    world.run(NOW + timedelta(days=8))
    (properties,) = _events(world, push.RECORDING_DAYS_EVENT)
    assert properties['mobile_app_active_after_first_silence'] is False


# ------------------------------------------------------------------ the job's entry


def test_the_job_entry_needs_the_run_lock(world: World):
    asyncio.run(push.run_skip_day_silence_pass(False))
    assert world.reads == []
    asyncio.run(push.run_skip_day_silence_pass(True))
    assert world.reads


def test_the_job_entry_swallows_a_failing_pass(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    async def broken(now: Optional[datetime] = None) -> None:
        raise RuntimeError('redis down')

    monkeypatch.setattr(push, 'run_skip_day_silence_push', broken)
    with caplog.at_level(logging.ERROR):
        asyncio.run(push.run_skip_day_silence_pass(True))
    assert 'skip_day_silence_push pass failed error_type=RuntimeError' in caplog.text


# ------------------------------------------------------------------ connected, no conversation


@pytest.mark.parametrize('record', ['upload_arrived', 'upload_unfinished', 'listen_session'])
def test_audio_that_reached_the_server_without_a_conversation_is_no_due_moment_in_either_arm(
    world: World, record: str, caplog
):
    world.add(CONTROL_UID)
    world.capture = {TEST_UID: record, CONTROL_UID: record}
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[f'connected_{record}'] == 2
    assert world.sent == [] and world.events == [] and world.claim_keys() == []
    assert 'due=0 connected_no_conversation=2 sent=0' in caplog.text


def test_the_capture_read_spans_the_silence_and_the_last_day(world: World):
    world.run()
    ((uid, silent_since, day_ago, now),) = world.capture_reads
    assert uid == TEST_UID and now == NOW
    assert silent_since == NOW - timedelta(hours=30) and day_ago == NOW - timedelta(hours=24)


def test_the_dry_run_counts_connected_accounts_on_its_pass_line(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.add(CONTROL_UID)
    world.capture = {CONTROL_UID: 'upload_unfinished'}
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.WOULD_SEND] == 1 and outcomes['connected_upload_unfinished'] == 1
    assert (
        'skip_day_silence_push pass mode=dry_run complete=True wearers=2 in_hour=2 due=1 connected_no_conversation=1 '
        'sent=0' in caplog.text
    )
    assert f'would_send uid={CONTROL_UID}' not in caplog.text


def test_a_connected_test_arm_account_keeps_the_24h_push(world: World):
    world.add(TEST_UID, paid=True)
    world.capture = {TEST_UID: 'upload_arrived'}
    world.run(NOW - timedelta(minutes=15))  # the previous tick
    assert push.handles(TEST_UID, NOW) is False
    old, new = world.tick(NOW)
    assert old[old_push.SENT] == 1 and new['connected_upload_arrived'] == 1
    assert [intent.source for intent in world.sent] == ['silent_device_push']


def test_a_failed_capture_read_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    def broken(*_args: Any) -> None:
        raise RuntimeError('firestore down')

    monkeypatch.setattr(push.notification_db, 'capture_since', broken)
    assert world.run()['error'] == 1
    assert world.sent == [] and world.events == []


# ------------------------------------------------------------------ the rule's payload

_BUILT_IN_FINGERPRINT = push.push_config.fingerprint_of(push.FLAG_KEY, push.BUILT_IN)


def test_with_no_payload_the_pass_says_it_ran_on_the_built_in_values(world: World, caplog):
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    assert (
        f'skip_day_silence_push config source=built_in fingerprint={_BUILT_IN_FINGERPRINT} daily_cap=2000 languages=0'
        in caplog.text
    )


def test_the_built_in_values_written_as_a_payload_send_the_same_push(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog
):
    _write_rule(monkeypatch, **push.push_config.silence_payload(push.BUILT_IN))
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    (intent,) = world.sent
    assert (intent.title, intent.body) == (
        'Omi heard nothing yesterday',
        "Put it on today. Tap to check it's connected.",
    )
    assert dict(intent.data) == push.PUSH_DATA
    assert f'skip_day_silence_push config source=payload fingerprint={_BUILT_IN_FINGERPRINT} ' in caplog.text


def test_the_payload_sets_what_the_push_says_and_where_it_opens(world: World, monkeypatch: pytest.MonkeyPatch):
    _write_rule(
        monkeypatch,
        title='A quiet day',
        body='Wear it today.',
        route='/conversations',
        text={'es': {'title': 'Un día en silencio', 'body': 'Póntelo hoy.'}},
    )
    world.run()
    (intent,) = world.sent
    assert (intent.title, intent.body) == ('A quiet day', 'Wear it today.')
    assert dict(intent.data) == {'type': 'silent_device', 'navigate_to': '/conversations'}
    # The experiment is as it was: the same account, the same arm, one exposure.
    assert world.exposures() == [(TEST_UID, 'test')]


def test_an_account_gets_the_push_in_its_language_when_the_payload_has_it(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    _write_rule(monkeypatch, text={'es': {'title': 'Un día en silencio', 'body': 'Póntelo hoy.'}})
    world.users[TEST_UID]['language'] = 'es'
    world.run()
    (intent,) = world.sent
    assert (intent.title, intent.body) == ('Un día en silencio', 'Póntelo hoy.')


def test_a_payload_that_does_not_read_leaves_the_push_as_it_was(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    fallbacks: List[Dict[str, Any]] = []
    monkeypatch.setattr(push.push_rule, 'record_fallback', lambda **fields: fallbacks.append(fields))
    # One field reads and one does not: none of it is used. The send hour is not the payload's to set.
    _write_rule(monkeypatch, title='A quiet day', send_hour_local=9)
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    assert world.sent[0].title == 'Omi heard nothing yesterday'
    assert 'skip_day_silence_push payload_refused field=payload' in caplog.text
    assert f'skip_day_silence_push config source=built_in fingerprint={_BUILT_IN_FINGERPRINT} ' in caplog.text
    assert [(f['component'], f['from_mode'], f['to_mode'], f['outcome']) for f in fallbacks] == [
        ('feature_flags', 'skip_day_silence_push_payload', 'skip_day_silence_push_built_in', 'degraded')
    ]


# ------------------------------------------------------------------ accounts that asked for deletion


def test_a_marked_account_gets_no_push_until_the_mark_is_cleared(world: World) -> None:
    other = next(uid for uid in (f'other-{n}' for n in range(50)) if push.arm_for(uid) == push.TEST)
    world.add(other)
    world.marks.uids = {TEST_UID}
    outcomes = world.run()
    assert [intent.user_id for intent in world.sent] == [other]
    assert outcomes['mass_send_skipped'] == 1 and world.marks.loads == 1
    # Not counted in the experiment either.
    assert TEST_UID not in {uid for uid, *_ in world.events}
    world.marks.uids = set()
    world.run()
    assert [intent.user_id for intent in world.sent] == [other, TEST_UID]


def test_no_push_goes_out_while_the_marks_cannot_be_read(world: World) -> None:
    world.marks.readable = False
    assert world.run()['mass_send_skipped'] == 1 and world.sent == []
    # It reached nobody, so the 24 to 72 h push must not leave these accounts to it.
    assert world.redis.get('skip_day_silence_push:heartbeat') is None
    world.marks.readable = True
    world.run()
    assert world.redis.get('skip_day_silence_push:heartbeat') is not None
