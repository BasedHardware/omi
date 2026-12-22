"""The wear reactivation sequence: the owner index, the steps and their days, each arm, the limits and the switch."""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

import database.notifications as notification_db
import database.redis_db as redis_db
import database.wear_reactivation as reactivation_db
import utils.other.first_week_silence_push as first_week
import utils.other.silent_device_push as old_push
import utils.other.wear_reactivation as push
from database.wear_reactivation import Account, PendantHistory
from utils.notification_dispatch import NotificationDispatchOutcome, NotificationDispatchStatus, NotificationKind
from utils.omi_flags import FlagRule, Snapshot

# 10:05 in Los Angeles (PST, UTC-8): the first tick of the send hour.
NOW = datetime(2026, 12, 2, 18, 5, tzinfo=timezone.utc)
LA, TOKYO, NEW_YORK = 'America/Los_Angeles', 'Asia/Tokyo', 'America/New_York'


def _uid_in(arm: str, skip: int = 0) -> str:
    return [f'uid-{n}' for n in range(1000) if push.arm_for(f'uid-{n}') == arm][skip]


TEST_UID, CONTROL_UID = _uid_in(push.TEST), _uid_in(push.CONTROL)


class FakeRedis:
    """The Redis calls the claims modules make, with expiry on the world's clock."""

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

    def hget(self, key: str, field: str) -> Optional[str]:
        return self.data[key].get(field) if self._live(key) else None

    def hmget(self, key: str, *fields: str) -> List[Optional[str]]:
        return [self.hget(key, field) for field in fields]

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
        target = self._zset(key, create=True)
        for member, score in mapping.items():
            target[member] = float(score)
        return len(mapping)

    def zscore(self, key: str, member: str) -> Optional[float]:
        return self._zset(key).get(member)

    def zcard(self, key: str) -> int:
        return len(self._zset(key))

    @staticmethod
    def _bound(value: Any) -> float:
        return float(str(value))

    def zcount(self, key: str, low: Any, high: Any) -> int:
        return sum(1 for score in self._zset(key).values() if self._bound(low) <= score <= self._bound(high))

    def zrangebyscore(self, key: str, low: Any, high: Any, start: int = 0, num: Optional[int] = None) -> List[str]:
        rows = sorted((s, m) for m, s in self._zset(key).items() if self._bound(low) <= s <= self._bound(high))
        rows = rows[start:] if num is None else rows[start : start + num]
        return [m for _s, m in rows]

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
    """The reads and writes the pass makes, with a clock, so several weeks can be played."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = NOW
        self.redis = FakeRedis(lambda: self.now.timestamp())
        self.users: Dict[str, Dict[str, Any]] = {}
        # Pairing timestamps (from paired_pendants / first_device_paired_at) and newest pendant conversation end.
        self.paired_at: Dict[str, datetime] = {}
        self.last_seen: Dict[str, datetime] = {}
        self.last_end: Dict[str, datetime] = {}
        self.unproven: set[str] = set()
        self.recordings: Dict[str, Tuple[str, ...]] = {}
        self.relayed: set[Tuple[str, str]] = set()
        self.tokens: Dict[str, List[str]] = {}
        self.deleting: set[str] = set()
        self.capture: Dict[str, str] = {}
        self.first_week_enrolled: set[str] = set()
        self.on_tokens: Optional[Callable[[], None]] = None
        self.sent: List[Any] = []
        self.events: List[Tuple[str, str, Dict[str, Any], Optional[datetime]]] = []
        self.accept: Callable[[str], bool] = lambda event: True
        self.posthog = True
        self.delivered = 1
        self.reads: List[str] = []
        self.failing: set[str] = set()
        self.rule: Optional[FlagRule] = FlagRule(push.REACTIVATION_FLAG_KEY, active=True, variant='on')

        async def run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
            return fn(*args)

        def paired_accounts_page(after: Optional[Tuple[datetime, str]], limit: int) -> List[Account]:
            self.reads.append('page')
            rows = sorted(
                ((paired_at, uid) for uid, paired_at in self.paired_at.items() if uid in self.users),
                key=lambda item: (item[0], item[1]),
            )
            if after is not None:
                rows = [item for item in rows if item > after]
            return [Account(uid, self.users[uid].get('time_zone'), paired_at) for paired_at, uid in rows[:limit]]

        def pendant_history(uid: str, rows: int) -> Optional[PendantHistory]:
            self.reads.append(f'pendant:{uid}:{rows}')
            if uid in self.failing:
                raise RuntimeError('firestore down')
            if uid not in self.last_end:
                return None
            unproven = uid in self.unproven
            return PendantHistory(self.last_end[uid], not unproven, self.recordings.get(uid, ()) if unproven else ())

        def user(uid: str) -> Optional[Dict[str, Any]]:
            self.reads.append(f'user:{uid}')
            return self.users.get(uid)

        def capture_since(uid: str, silent_since: datetime, day_ago: datetime, now: datetime) -> Optional[str]:
            assert silent_since == day_ago == now - push.CAPTURE_WINDOW
            return self.capture.get(uid)

        def tokens(uid: str, **_kwargs: Any) -> List[str]:
            if self.on_tokens is not None:
                self.on_tokens()
            return list(self.tokens.get(uid, []))

        def snapshot() -> Snapshot:
            # The first-week experiment's rule too: the pass asks whether it enrolls an owner.
            rules = {
                first_week.FLAG_KEY: FlagRule(
                    first_week.FLAG_KEY, active=True, allow_uids=frozenset(self.first_week_enrolled)
                )
            }
            if self.rule is not None:
                rules[push.REACTIVATION_FLAG_KEY] = self.rule
            return Snapshot(rules=rules)

        def dispatch(intent: Any) -> NotificationDispatchOutcome:
            if intent.before_send is not None and not intent.before_send():
                return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=0)
            self.sent.append(intent)
            return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=self.delivered)

        def emit(*, uid: str, event: str, properties: Any, timestamp: Optional[datetime] = None) -> bool:
            accepted = self.accept(event)
            if accepted:
                self.events.append((uid, event, dict(properties), timestamp))
            return accepted

        class _Client:
            pass

        monkeypatch.setattr(redis_db, 'r', self.redis, raising=False)
        monkeypatch.setattr(push, 'run_blocking', run_blocking)
        monkeypatch.setattr(push.reactivation_db, 'get_paired_accounts_page', paired_accounts_page)
        monkeypatch.setattr(push.reactivation_db, 'get_pendant_history', pendant_history)
        monkeypatch.setattr(push.notification_db, 'get_silent_device_user', user)
        monkeypatch.setattr(
            push.notification_db, 'recording_relayed_by_phone_app', lambda uid, rid: (uid, rid) in self.relayed
        )
        monkeypatch.setattr(push.notification_db, 'capture_since', capture_since)
        monkeypatch.setattr(push.notification_db, 'get_all_tokens', tokens)
        monkeypatch.setattr(push, 'account_deletion_blocks_user_work', lambda uid: uid in self.deleting)
        monkeypatch.setattr(push, 'dispatch_notification', dispatch)
        monkeypatch.setattr(push, 'emit_product_event', emit)
        monkeypatch.setattr(push, 'get_server_posthog_client', lambda event='': _Client() if self.posthog else None)
        monkeypatch.setattr(push.omi_flags, 'snapshot', snapshot)

    def first_pendant_ended(self, uid: str, at: datetime) -> None:
        """What the skip-day pass keeps in Redis about the owner's first proven pendant conversation."""
        self.redis.set(f'skip_day_silence_push:first:{uid}', str(int(at.timestamp())))

    def add(
        self,
        uid: str,
        silent_hours: Optional[float] = 80,
        time_zone: Optional[str] = LA,
        paired_at: Optional[datetime] = None,
    ) -> None:
        """An account whose newest pendant activity ended ``silent_hours`` ago (None: phone-only, not paired)."""
        self.users[uid] = {'time_zone': time_zone, 'fcm_token': 'legacy'}
        if silent_hours is not None:
            last = self.now - timedelta(hours=silent_hours)
            self.paired_at[uid] = paired_at or last
            self.last_end[uid] = last
        elif paired_at is not None:
            self.paired_at[uid] = paired_at
        self.tokens[uid] = [f'token-{uid}']

    def run(self) -> Counter[str]:
        outcomes = asyncio.run(push.run_wear_reactivation(self.now))
        assert outcomes is not None
        return outcomes

    def step(self, uid: str) -> int:
        return int(self.redis.hgetall(f'wear_reactivation:state:{uid}').get('step', 0))

    def next_at(self, uid: str) -> Optional[datetime]:
        score = self.redis.zscore('wear_reactivation:next', uid)
        return datetime.fromtimestamp(score, tz=timezone.utc) if score is not None else None

    def named(self, event: str) -> List[Tuple[str, Dict[str, Any], Optional[datetime]]]:
        return [(uid, properties, at) for uid, name, properties, at in self.events if name == event]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


@pytest.fixture
def stopwatch(world: World, monkeypatch: pytest.MonkeyPatch) -> Dict[str, float]:
    """The pass's stopwatch: at ``at`` seconds, plus ``per_read`` for every read made so far."""
    watch = {'at': 0.0, 'per_read': 0.0}
    monkeypatch.setattr(push, 'monotonic', lambda: watch['at'] + watch['per_read'] * len(world.reads))
    return watch


# ------------------------------------------------------------------ rule, arms, copy


def test_control_is_the_tenth_the_spec_names() -> None:
    for uid in ('a', 'uid-1', 'viUv7', 'x' * 28):
        bucket = int(hashlib.sha256(f'wear-reactivation-v1:{uid}'.encode()).hexdigest(), 16) % 100
        assert push.arm_for(uid) == ('control' if bucket < 10 else 'test')
    share = sum(push.arm_for(f'owner-{n}') == push.CONTROL for n in range(5000)) / 5000
    assert 0.08 < share < 0.12


def test_the_steps_and_their_days() -> None:
    assert [push.step_for(n).slug for n in (1, 2)] == ['whats_new', 'connect_ai']
    later = [push.step_for(n).slug for n in range(3, 3 + 2 * len(push.ROTATION))]
    assert later[: len(push.ROTATION)] == later[len(push.ROTATION) :] == [step.slug for step in push.ROTATION]
    assert len(push.ROTATION) >= 6
    assert [push.gap_after(n) for n in (1, 2, 3, 4, 9)] == [
        timedelta(days=7),
        timedelta(days=14),
        timedelta(days=14),
        timedelta(days=14),
        timedelta(days=14),
    ]
    assert [push.step_label(n) for n in (1, 2, 3, 4, 20)] == ['r1', 'r2', 'later', 'later', 'later']
    assert push.SILENT_AFTER == timedelta(hours=72) and push.SEND_LOCAL_HOUR == 10
    assert push.OLD_PUSH_GAP == old_push.MIN_GAP
    assert reactivation_db._PENDANT_SOURCES == notification_db.OMI_DEVICE_SOURCES
    assert reactivation_db._PHONE_APP_PLATFORMS == notification_db.PHONE_APP_PLATFORMS


def test_omi_for_mac_is_never_scheduled_or_sent_and_legacy_state_advances_cleanly(world: World) -> None:
    """Regression (R-20261214-01): omi_for_mac is absent from sequence & rotation, and legacy step>=2 state transitions cleanly."""
    all_steps = [push.step_for(n) for n in range(1, 50)]
    assert all(step.slug != 'omi_for_mac' for step in all_steps)
    assert all('macos.omi.me' not in f'{step.title} {step.body}'.lower() for step in all_steps)
    assert all('omi for mac' not in f'{step.title} {step.body}'.lower() for step in all_steps)

    # Owner A already received legacy step 2 (omi_for_mac) before this change shipped:
    # next pass advances cleanly to step 3 (meeting) without crashing or re-sending omi_for_mac/whats_new.
    legacy_uid = _uid_in(push.TEST, skip=1)
    world.add(legacy_uid, silent_hours=300)
    lapse_ts = int(world.last_end[legacy_uid].timestamp())
    world.redis.zadd('wear_reactivation:owners', {legacy_uid: lapse_ts})
    world.redis.zadd('wear_reactivation:next', {legacy_uid: int(NOW.timestamp()) - 60})
    world.redis.hset(
        f'wear_reactivation:state:{legacy_uid}',
        mapping={
            'lapse': str(lapse_ts),
            'step': '2',
            'last': str(int((NOW - timedelta(days=7)).timestamp())),
            'tz': LA,
        },
    )
    world.redis.set(f'wear_reactivation:assigned:{legacy_uid}', 'test')
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '2099-01-01T00:00:00+00:00|zzz', 'loops': '1'})

    outcomes = world.run()
    assert outcomes['sent:later'] == 1
    assert world.step(legacy_uid) == 3
    assert len(world.sent) == 1
    assert world.sent[0].title == push.step_for(3).title
    result = world.named(push.RESULT_EVENT)[0][1]
    assert result['step'] == 3 and result['step_id'] == 'meeting'

    # Owner B already had legacy step 2 (omi_for_mac) and records again: conversion emits cleanly without crashing.
    converted_uid = _uid_in(push.TEST, skip=2)
    world.add(converted_uid, silent_hours=300)
    old_lapse_ts = int(world.last_end[converted_uid].timestamp())
    world.redis.zadd('wear_reactivation:owners', {converted_uid: old_lapse_ts})
    world.redis.zadd('wear_reactivation:next', {converted_uid: int(NOW.timestamp()) - 60})
    world.redis.hset(
        f'wear_reactivation:state:{converted_uid}',
        mapping={
            'lapse': str(old_lapse_ts),
            'step': '2',
            'last': str(int((NOW - timedelta(days=2)).timestamp())),
            'tz': LA,
        },
    )
    world.redis.set(f'wear_reactivation:assigned:{converted_uid}', 'test')
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '2099-01-01T00:00:00+00:00|zzz', 'loops': '1'})
    world.last_end[converted_uid] = NOW - timedelta(hours=1)

    outcomes2 = world.run()
    assert outcomes2['recorded_again:test'] == 1
    recorded = [props for uid, props, _at in world.named(push.RECORDED_EVENT) if uid == converted_uid]
    assert len(recorded) == 1
    assert recorded[0]['steps'] == 2 and recorded[0]['last_step_id'] != 'omi_for_mac'
    assert world.step(converted_uid) == 0


def test_the_copy_is_plain_and_names_no_offer() -> None:
    banned = re.compile(
        r'\b(free|discount|price|offer|deal|sale|upgrade|plan|subscription|subscribe|trial|billing|pay|paid|\$|%)',
        re.IGNORECASE,
    )
    for step in push.SEQUENCE + push.ROTATION:
        text = f'{step.title} {step.body}'
        assert '\u2014' not in text and '\u2013' not in text and '!' not in text
        assert not banned.search(text), text
        assert len(step.title) <= 40 and len(step.body) <= 110, step.slug


def test_every_tap_target_is_a_route_the_app_opens() -> None:
    routes = (Path(__file__).resolve().parents[3] / 'app/lib/pages/home/home_deep_links.dart').read_text()
    for step in push.SEQUENCE + push.ROTATION:
        alias = step.navigate_to.strip('/').split('/')[0]
        assert f"'{alias}'" in routes, step.navigate_to


def test_the_rule_is_the_switch_and_carries_the_cap(world: World) -> None:
    world.rule = None
    assert push.settings() == (push.MODE_OFF, 0)
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=False, variant='on')
    assert push.settings() == (push.MODE_OFF, 0)
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True)
    assert push.settings() == (push.MODE_DRY_RUN, push.DEFAULT_DAILY_CAP)
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True, variant='dry_run', payload='{"daily_cap": 500}')
    assert push.settings() == (push.MODE_DRY_RUN, 500)
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True, variant='on', payload='{"daily_cap": 10000}')
    assert push.settings() == (push.MODE_ON, 10000)
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True, variant='on', payload='{"daily_cap": 999999}')
    assert push.settings() == (push.MODE_ON, push.MAX_DAILY_CAP)
    assert push.DEFAULT_DAILY_CAP == 3000 and push.MAX_DAILY_CAP == 30000


@pytest.mark.parametrize('payload', ['{', '[]', '{"daily_cap": "many"}', '{"daily_cap": true}', '{"daily_cap": -5}'])
def test_an_unreadable_payload_keeps_the_launch_cap(world: World, payload: str, caplog) -> None:
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True, variant='on', payload=payload)
    with caplog.at_level(logging.ERROR):
        assert push.settings() == (push.MODE_ON, push.DEFAULT_DAILY_CAP)
    assert 'wear_reactivation payload_unreadable daily_cap=3000' in caplog.text


def test_off_reads_nothing(world: World) -> None:
    world.add(TEST_UID)
    world.rule = None
    assert asyncio.run(push.run_wear_reactivation(world.now)) is None
    asyncio.run(push.run_wear_reactivation_pass(True))
    assert world.reads == [] and world.redis.keys() == []


def test_no_pass_without_the_run_lock(world: World) -> None:
    world.add(TEST_UID)
    asyncio.run(push.run_wear_reactivation_pass(False))
    assert world.reads == [] and world.redis.keys() == []


def test_a_failing_pass_does_not_escape(world: World, caplog) -> None:
    world.add(TEST_UID)

    def redis_down(key: str) -> Dict[str, str]:
        raise RuntimeError('redis down')

    world.redis.hgetall = redis_down  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR):
        asyncio.run(push.run_wear_reactivation_pass(True))
    assert 'wear_reactivation pass failed error_type=RuntimeError' in caplog.text
    assert world.sent == [] and world.events == []


# ------------------------------------------------------------------ the owner index


def test_the_sweep_indexes_paired_owners_with_recordings_and_skips_phone_only(world: World) -> None:
    world.add('a-owner', silent_hours=200)
    world.add('b-phone-only', silent_hours=None)
    world.add('c-paired-no-convo', silent_hours=None, paired_at=NOW - timedelta(hours=150))
    world.now = NOW - timedelta(hours=3)  # nobody's 10:00 hour: the sweep alone
    outcomes = world.run()
    assert outcomes['sweep_new_owner'] == 1 and outcomes['sweep_no_pendant_row'] == 1
    assert sorted(world.redis.data['wear_reactivation:owners']) == ['a-owner']
    # Phone-only user is never read; paired owners read only 1 newest conversation row (not 5).
    assert 'pendant:b-phone-only:1' not in world.reads
    assert 'pendant:a-owner:1' in world.reads and 'pendant:c-paired-no-convo:1' in world.reads
    assert world.sent == [] and world.events == []


def test_pairing_timestamp_newer_than_recording_never_triggers_false_conversion_or_delays_lapse(world: World) -> None:
    """Regression for F1/F2: pairing-state sync timestamps never count as pendant recordings."""
    recorded_at = NOW - timedelta(days=10)
    # Pairing state was synced much later (e.g. app update on Dec 18), after the last recording.
    world.add(TEST_UID, silent_hours=240, paired_at=NOW - timedelta(hours=1))
    world.last_end[TEST_UID] = recorded_at
    assert world.run()['sent:r1'] == 1
    assert world.step(TEST_UID) == 1
    # Lapse is anchored at the true recording end (10 days ago), not the 1h-old pairing timestamp.
    assert int(world.redis.hgetall(f'wear_reactivation:state:{TEST_UID}')['lapse']) == int(recorded_at.timestamp())
    # A subsequent sweep seeing an even newer pairing timestamp must not emit Wear Reactivation Recorded.
    world.paired_at[TEST_UID] = NOW + timedelta(minutes=30)
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '', 'loops': '1'})
    world.now = NOW + timedelta(hours=1)
    outcomes = world.run()
    assert outcomes['sweep_unchanged'] == 1
    assert world.step(TEST_UID) == 1
    assert world.named(push.RECORDED_EVENT) == []


def test_the_sweep_goes_round_in_slices_and_keeps_its_place(world: World) -> None:
    total = push.SWEEP_ACCOUNTS_FIRST_LOOP + 500
    assert push.SWEEP_ACCOUNTS_PER_PASS < total and push.SWEEP_PAGE_ACCOUNTS < push.SWEEP_ACCOUNTS_PER_PASS
    base_paired = NOW - timedelta(days=30)
    for n in range(total):
        # Include ties on identical first_device_paired_at to prove (paired_at, uid) keyset pagination.
        world.add(
            f'acct-{n:05d}',
            silent_hours=None,
            paired_at=base_paired + timedelta(seconds=n // 10),
        )
    world.now = NOW - timedelta(hours=3)
    # The first sweep reads the larger slice a pass.
    assert world.run()['sweep_no_pendant_row'] == push.SWEEP_ACCOUNTS_FIRST_LOOP
    first_stop = push.SWEEP_ACCOUNTS_FIRST_LOOP - 1
    first_cursor = f'{(base_paired + timedelta(seconds=first_stop // 10)).isoformat()}|acct-{first_stop:05d}'
    assert world.redis.hgetall('wear_reactivation:sweep') == {'cursor': first_cursor, 'loops': '0'}
    outcomes = world.run()
    assert outcomes['sweep_no_pendant_row'] == 500 and outcomes['sweep_finished'] == 1
    assert world.redis.hgetall('wear_reactivation:sweep') == {'cursor': '', 'loops': '1'}
    # After it a pass reads the smaller slice, from the start again.
    assert world.run()['sweep_no_pendant_row'] == push.SWEEP_ACCOUNTS_PER_PASS
    second_stop = push.SWEEP_ACCOUNTS_PER_PASS - 1
    second_cursor = f'{(base_paired + timedelta(seconds=second_stop // 10)).isoformat()}|acct-{second_stop:05d}'
    assert world.redis.hgetall('wear_reactivation:sweep') == {'cursor': second_cursor, 'loops': '1'}


def test_legacy_bare_uid_sweep_cursor_restarts_indexed_sweep_cleanly(world: World) -> None:
    world.add('a-owner', silent_hours=200)
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': 'legacy-bare-uid', 'loops': '2'})
    world.now = NOW - timedelta(hours=3)
    outcomes = world.run()
    assert outcomes['sweep_new_owner'] == 1 and outcomes['sweep_finished'] == 1
    assert world.redis.hgetall('wear_reactivation:sweep') == {'cursor': '', 'loops': '3'}


def test_get_paired_accounts_page_uses_indexed_first_device_paired_at_query_and_cursor() -> None:
    calls: Dict[str, Any] = {'order_by': [], 'start_after': None, 'limit': None, 'select': None}

    class _Doc:
        def __init__(self, doc_id: str, data: Dict[str, Any]) -> None:
            self.id = doc_id
            self._data = data

        def to_dict(self) -> Dict[str, Any]:
            return self._data

    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

    class _Query:
        def order_by(self, field: str, direction: Any = None) -> '_Query':
            calls['order_by'].append(field)
            return self

        def start_after(self, cursor: Dict[str, Any]) -> '_Query':
            calls['start_after'] = cursor
            return self

        def limit(self, value: int) -> '_Query':
            calls['limit'] = value
            return self

        def select(self, fields: List[str]) -> '_Query':
            calls['select'] = list(fields)
            return self

        def stream(self):
            return [
                _Doc(
                    'uid-paired',
                    {
                        'time_zone': LA,
                        'first_device_paired_at': t1,
                    },
                )
            ]

    class _Users(_Query):
        def document(self, doc_id: str) -> str:
            return f'doc_ref:{doc_id}'

    class _Client:
        def collection(self, name: str) -> _Users:
            assert name == 'users'
            return _Users()

    after = (t1, 'uid-prev')
    page = reactivation_db.get_paired_accounts_page(after, 250, firestore_client=_Client())
    assert calls['order_by'] == ['first_device_paired_at', '__name__']
    assert calls['start_after'] == {'first_device_paired_at': t1, '__name__': 'doc_ref:uid-prev'}
    assert calls['limit'] == 250
    assert calls['select'] == ['time_zone', 'first_device_paired_at']
    assert page == [Account('uid-paired', LA, t1)]


def test_a_sweep_that_reads_nothing_stays_where_it_was(world: World, caplog) -> None:
    batch = push._SWEEP_BATCH
    base_paired = NOW - timedelta(hours=200)
    for n in range(2 * batch):
        world.add(f'acct-{n:03d}', silent_hours=200, paired_at=base_paired)
    second = {f'acct-{n:03d}' for n in range(batch, 2 * batch)}
    world.failing.update(second)
    world.now = NOW - timedelta(hours=3)
    with caplog.at_level(logging.ERROR):
        outcomes = world.run()
    assert outcomes['sweep_new_owner'] == batch and outcomes['sweep_stopped'] == 1
    expected_cursor = f'{base_paired.isoformat()}|acct-{batch - 1:03d}'
    assert world.redis.hgetall('wear_reactivation:sweep')['cursor'] == expected_cursor
    assert 'wear_reactivation sweep_failed error_type=RuntimeError' in caplog.text
    # One account that cannot be read does not hold the sweep back.
    world.failing = {f'acct-{batch:03d}'}
    outcomes = world.run()
    assert outcomes['sweep_error'] == 1 and outcomes['sweep_new_owner'] == batch - 1
    # Past the account that failed, to the end of the sweep.
    assert outcomes['sweep_finished'] == 1


# ------------------------------------------------------------------ the sequence


def test_the_whole_sequence_then_a_recording_ends_it(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    lapse = world.last_end[TEST_UID]
    assert world.run()['sent:r1'] == 1
    first = world.sent[0]
    assert (first.title, first.body) == (push.SEQUENCE[0].title, push.SEQUENCE[0].body)
    assert first.kind == NotificationKind.SILENT_DEVICE and first.source == 'wear_reactivation'
    assert first.data == {'type': 'wear_reactivation', 'navigate_to': '/conversations', '_wear_morning': '1'}
    exposures = world.named('$feature_flag_called')
    assert len(exposures) == 1
    assert exposures[0][1]['$feature_flag'] == 'wear-reactivation-v1'
    assert exposures[0][1]['$feature_flag_response'] == exposures[0][1]['$feature/wear-reactivation-v1'] == 'test'
    assert exposures[0][1]['$insert_id'] and exposures[0][1]['channel'] == 'push'
    result = world.named(push.RESULT_EVENT)[0][1]
    assert (result['step'], result['step_id'], result['outcome'], result['arm']) == (1, 'whats_new', 'sent', 'test')
    assert result['$feature/wear-reactivation-v1'] == 'test' and result['silent_days'] == 3
    assert result['channel'] == 'push'
    # The 24 to 72 h push is held back, as after any wear push.
    assert world.redis.ttl(f'users:{TEST_UID}:silent_device_push') > 6 * 86400

    # The rest of the hour and the days before the gap is over: nothing.
    for hours in (0.25, 24, 48, 72):
        world.now = NOW + timedelta(hours=hours)
        assert not any(name.startswith('sent') for name in world.run())
    days = 0
    for number, gap in ((2, 7), (3, 14), (4, 14)):
        days += gap
        world.now = NOW + timedelta(days=days - 1)
        world.run()
        assert world.step(TEST_UID) == number - 1
        world.now = NOW + timedelta(days=days)
        outcomes = world.run()
        assert outcomes[f'sent:{push.step_label(number)}'] == 1, (number, outcomes)
        assert world.sent[-1].title == push.step_for(number).title
    assert [e[1]['step_id'] for e in world.named(push.RESULT_EVENT)] == [
        'whats_new',
        'connect_ai',
        'meeting',
        'daily_recap',
    ]
    assert len(world.named('$feature_flag_called')) == 1

    # A new pendant recording ends the sequence: reported once, timed at the recording.
    recorded = world.now + timedelta(days=2)
    world.last_end[TEST_UID] = recorded
    world.now = recorded + timedelta(hours=1)
    assert world.run()['sweep_recorded_again:test'] == 1
    ((uid, properties, at),) = world.named(push.RECORDED_EVENT)
    assert uid == TEST_UID and at == recorded
    assert properties['steps'] == 4 and properties['arm'] == 'test' and properties['last_step_id'] == 'daily_recap'
    assert properties['silent_days'] == (recorded - lapse).days and properties['hours_since_last_step'] == 48
    assert properties['channel'] == 'push'
    assert world.step(TEST_UID) == 0
    assert world.next_at(TEST_UID) == recorded.replace(microsecond=0) + timedelta(hours=72)
    assert world.run()['sweep_unchanged'] == 1 and len(world.named(push.RECORDED_EVENT)) == 1

    # A later silence starts at step 1 again, with no second exposure.
    world.now = NOW + timedelta(days=days + 6)
    assert world.run()['sent:r1'] == 1
    assert len(world.named('$feature_flag_called')) == 1


def test_control_takes_the_same_steps_and_gets_no_push(world: World) -> None:
    world.add(CONTROL_UID, silent_hours=80)
    assert world.run()['control_held:r1'] == 1
    assert world.sent == []
    assert world.named('$feature_flag_called')[0][1]['$feature_flag_response'] == 'control'
    result = world.named(push.RESULT_EVENT)[0][1]
    assert (result['outcome'], result['accepted'], result['step'], result['arm']) == (
        'control_held',
        False,
        1,
        'control',
    )
    assert world.step(CONTROL_UID) == 1
    # No hold on the 24 to 72 h push: control keeps today's pushes.
    assert not world.redis.exists(f'users:{CONTROL_UID}:silent_device_push')
    world.now = NOW + timedelta(days=7)
    assert world.run()['control_held:r2'] == 1
    world.last_end[CONTROL_UID] = world.now + timedelta(hours=5)
    world.now += timedelta(hours=6)
    assert world.run()['sweep_recorded_again:control'] == 1
    assert world.named(push.RECORDED_EVENT)[0][1]['arm'] == 'control'


def test_step_one_waits_for_72_hours_and_the_10_oclock_hour(world: World) -> None:
    world.add(TEST_UID, silent_hours=60)
    assert world.run()['sweep_new_owner'] == 1 and world.sent == []
    # 84 hours silent at the next 10:00; an hour earlier it is 09:00 there.
    world.now = NOW + timedelta(hours=23)
    assert world.run()['moved_to_send_hour'] == 1 and world.sent == []
    assert world.next_at(TEST_UID) == NOW.replace(minute=0) + timedelta(days=1)
    world.now = NOW + timedelta(days=1)
    assert world.run()['sent:r1'] == 1


@pytest.mark.parametrize(('hours_after_ten', 'sent'), [(0, True), (3.9, True), (4, False), (-0.2, False)])
def test_a_step_goes_out_from_10_to_13_59_local(world: World, hours_after_ten: float, sent: bool) -> None:
    """A morning's wave has sixteen passes to go out in. Outside them the owner waits for the next 10:00."""
    ten = NOW.replace(minute=0)
    world.add(TEST_UID, silent_hours=120)
    world.now = ten + timedelta(hours=hours_after_ten)
    outcomes = world.run()
    assert (outcomes['sent:r1'] == 1) is sent and (outcomes['moved_to_send_hour'] == 1) is not sent
    if not sent:
        assert world.next_at(TEST_UID) == ten + timedelta(days=1 if hours_after_ten > 0 else 0)


def test_an_owner_wearing_again_before_step_one_is_left_alone(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.now = NOW - timedelta(hours=3)
    world.run()
    world.last_end[TEST_UID] = NOW - timedelta(hours=1)
    world.now = NOW
    # The sweep has not come round: the step's own read sees the recording.
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '2099-01-01T00:00:00+00:00|zzz', 'loops': '1'})
    outcomes = world.run()
    assert outcomes['wearing'] == 1 and world.sent == [] and world.events == []
    assert world.next_at(TEST_UID) == NOW - timedelta(hours=1) + timedelta(hours=72)


@pytest.mark.parametrize(
    'setup, outcome, again',
    [
        (lambda w: w.users[TEST_UID].update(notifications_enabled=False), 'notifications_off', timedelta(days=7)),
        (lambda w: w.tokens.pop(TEST_UID), 'no_push_token', timedelta(days=7)),
        (lambda w: w.redis.set(f'users:{TEST_UID}:silent_device_push', '1', ex=7 * 86400), 'wear_push_today', None),
        (lambda w: w.redis.set(f'first_week_silence_push:today:{TEST_UID}', '1', ex=3600), 'wear_push_today', None),
        (lambda w: w.redis.set(f'skip_day_silence_push:today:{TEST_UID}', '1', ex=3600), 'wear_push_today', None),
        (lambda w: w.capture.update({TEST_UID: 'upload_arrived'}), 'connected_upload_arrived', None),
        (
            lambda w: (w.first_pendant_ended(TEST_UID, NOW - timedelta(days=9)), w.first_week_enrolled.add(TEST_UID)),
            'first_week',
            None,
        ),
    ],
)
def test_a_step_not_taken_is_looked_at_again_later(world: World, setup, outcome, again) -> None:
    world.add(TEST_UID, silent_hours=80)
    setup(world)
    outcomes = world.run()
    assert outcomes[outcome] == 1 and world.sent == [] and world.events == []
    assert world.step(TEST_UID) == 0
    expected = NOW + again if again is not None else NOW.replace(minute=0) + timedelta(days=1)
    assert world.next_at(TEST_UID) == expected
    assert world.redis.keys('wear_reactivation:today:*') == world.redis.keys('wear_reactivation:day:*') == []


def test_a_wear_push_from_yesterday_does_not_hold_the_step(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    # The 24 to 72 h push went 24 hours ago: its 7-day claim has 6 days left.
    world.redis.set(f'users:{TEST_UID}:silent_device_push', '1', ex=6 * 86400)
    assert world.run()['sent:r1'] == 1


def test_first_week_is_only_asked_about_a_new_silence(world: World) -> None:
    world.add(TEST_UID, silent_hours=16 * 24)
    world.first_week_enrolled.add(TEST_UID)
    world.first_pendant_ended(TEST_UID, NOW - timedelta(days=9))  # cannot be: the silence is older
    assert world.run()['sent:r1'] == 1


def test_a_new_owner_the_first_week_experiment_does_not_enroll_gets_the_step(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.first_pendant_ended(TEST_UID, NOW - timedelta(days=9))
    assert world.run()['sent:r1'] == 1


def test_an_enrolled_owner_past_the_first_week_days_gets_the_step(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.first_week_enrolled.add(TEST_UID)
    world.first_pendant_ended(TEST_UID, NOW - timedelta(days=40))
    assert world.run()['sent:r1'] == 1


@pytest.mark.parametrize('gone', ['account', 'deleting'])
def test_an_account_that_is_gone_leaves_the_sequence(world: World, gone: str) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.now = NOW - timedelta(hours=3)
    world.run()
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '2099-01-01T00:00:00+00:00|zzz', 'loops': '1'})
    if gone == 'account':
        del world.users[TEST_UID]
    else:
        world.deleting.add(TEST_UID)
    world.now = NOW
    outcomes = world.run()
    expected = {'account': 'no_account', 'deleting': 'account_deletion'}[gone]
    assert outcomes[expected] == 1 and world.sent == []
    assert world.redis.keys('wear_reactivation:state:*') == []
    assert world.next_at(TEST_UID) is None and world.redis.zscore('wear_reactivation:owners', TEST_UID) is None


def test_an_indexed_owner_with_no_pendant_conversation_keeps_their_place(world: World) -> None:
    """An owner who paired a pendant and has no conversation from it (or none left) is still one."""
    world.add(TEST_UID, silent_hours=80)
    world.now = NOW - timedelta(hours=3)
    world.run()
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '2099-01-01T00:00:00+00:00|zzz', 'loops': '1'})
    del world.last_end[TEST_UID]
    world.now = NOW
    assert world.run()['sent:r1'] == 1
    assert world.redis.zscore('wear_reactivation:owners', TEST_UID) is not None
    # The sweep leaves them as they are, and the next step keeps its gap.
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '', 'loops': '1'})
    world.now = NOW + timedelta(days=1)
    outcomes = world.run()
    assert outcomes['sweep_no_pendant_row'] == 1 and len(world.sent) == 1
    world.now = NOW + timedelta(days=7)
    assert world.run()['sent:r2'] == 1


def test_an_account_never_indexed_with_no_pendant_conversation_is_not_held(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    del world.last_end[TEST_UID]
    world.redis.zadd('wear_reactivation:next', {TEST_UID: int(NOW.timestamp()) - 60})
    world.redis.hset(f'wear_reactivation:state:{TEST_UID}', mapping={'tz': LA})
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '2099-01-01T00:00:00+00:00|zzz', 'loops': '1'})
    assert world.run()['no_pendant_row'] == 1 and world.sent == []
    assert world.next_at(TEST_UID) is None


def test_no_time_zone_no_step(world: World) -> None:
    world.add(TEST_UID, silent_hours=80, time_zone=None)
    outcomes = world.run()
    assert outcomes['time_zone_unknown'] == 1 and world.sent == []
    assert world.next_at(TEST_UID) == NOW + timedelta(days=1)
    # The sweep keeps the stored zone fresh, so one that appears is found.
    world.users[TEST_UID]['time_zone'] = LA
    world.run()
    world.now = NOW + timedelta(days=1)
    assert world.run()['sent:r1'] == 1


def test_a_time_zone_that_moved_is_read_fresh(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.now = NOW - timedelta(hours=3)
    world.run()
    world.redis.hset('wear_reactivation:sweep', mapping={'cursor': '2099-01-01T00:00:00+00:00|zzz', 'loops': '1'})
    world.users[TEST_UID]['time_zone'] = TOKYO
    world.now = NOW
    assert world.run()['not_send_hour'] == 1 and world.sent == []
    # 10:00 in Tokyo is 01:00 UTC.
    assert world.next_at(TEST_UID) == datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)
    world.now = datetime(2026, 12, 3, 1, 20, tzinfo=timezone.utc)
    assert world.run()['sent:r1'] == 1


def test_no_exposure_no_push_and_tomorrow_tries_again(world: World, caplog) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.accept = lambda event: event != '$feature_flag_called'
    assert world.run()[push.EXPOSURE_NOT_ACCEPTED] == 1
    assert world.sent == [] and world.events == [] and world.step(TEST_UID) == 0
    world.accept = lambda event: True
    world.now = NOW + timedelta(minutes=15)
    assert world.run()['sent:r1'] == 0  # the day's claim is spent
    world.now = NOW + timedelta(days=1)
    assert world.run()['sent:r1'] == 1


def test_posthog_unconfigured_runs_no_live_pass(world: World, caplog) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.posthog = False
    with caplog.at_level(logging.ERROR):
        assert world.run() == Counter({'posthog_unconfigured': 1})
    assert world.reads == [] and 'reason=posthog_unconfigured' in caplog.text


def test_a_push_no_device_took_is_reported_and_the_step_is_spent(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.delivered = 0
    assert world.run()['not_delivered:r1'] == 1
    result = world.named(push.RESULT_EVENT)[0][1]
    assert (result['outcome'], result['accepted']) == ('not_delivered', False)
    assert world.step(TEST_UID) == 1


def test_a_pass_past_its_cutoff_sends_nothing(world: World, stopwatch: Dict[str, float]) -> None:
    world.add(TEST_UID, silent_hours=80)

    def slow_read() -> None:
        stopwatch['at'] = push.PASS_BUDGET_SECONDS + push._CLAIM_GRACE_SECONDS + 1

    world.on_tokens = slow_read
    assert world.run()[push.PAST_CUTOFF] == 1
    assert world.sent == [] and world.events == [] and world.step(TEST_UID) == 0


def test_a_pass_out_of_time_takes_first_the_owners_whose_hours_end_soonest(
    world: World, stopwatch: Dict[str, float]
) -> None:
    # 13:05 in New York, the last of its send hours; 10:05 in Los Angeles, the first.
    for n in range(20):
        world.add(f'la-{n:02d}', silent_hours=80, time_zone=LA)
        world.add(f'ny-{n:02d}', silent_hours=80, time_zone=NEW_YORK)

    def out_of_time() -> None:
        stopwatch['at'] = push.PASS_BUDGET_SECONDS + 1

    world.on_tokens = out_of_time
    outcomes = world.run()
    taken = [uid for uid in world.users if world.step(uid) == 1]
    assert len(taken) == push._BATCH_SIZE and all(uid.startswith('ny-') for uid in taken)
    assert outcomes['deferred_budget'] == 40 - push._BATCH_SIZE
    # Those left out are still waiting: the next pass takes them, the rest of New York first.
    stopwatch['at'], world.on_tokens = 0.0, None
    world.now = NOW + timedelta(minutes=15)
    world.run()
    assert all(world.step(uid) == 1 for uid in world.users)


def test_a_busy_pass_gives_the_sweep_less_time(world: World, stopwatch: Dict[str, float]) -> None:
    for n in range(320):
        world.add(f'paired-{n:03d}', silent_hours=10)
    stopwatch['per_read'] = 0.1

    def swept(outcomes: Counter[str]) -> int:
        return sum(count for name, count in outcomes.items() if name.startswith('sweep_')) - outcomes.get(
            'sweep_finished', 0
        )

    assert swept(world.run()) == 320
    # More owners waiting than the pass counts as quiet (here ones whose accounts are gone).
    world.redis.zadd(
        'wear_reactivation:next', {f'gone-{n:03d}': NOW.timestamp() - 1 for n in range(push.BUSY_WAITING + 1)}
    )
    world.now = NOW + timedelta(minutes=15)
    busy = swept(world.run())
    assert 0 < busy <= push.BUSY_SWEEP_SECONDS / 0.1 + push._SWEEP_BATCH


# ------------------------------------------------------------------ limits


def test_the_daily_cap_is_hard_and_counts_both_arms(world: World) -> None:
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True, variant='on', payload='{"daily_cap": 3}')
    uids = [_uid_in(push.TEST, n) for n in range(4)] + [CONTROL_UID]
    for uid in uids:
        world.add(uid, silent_hours=80)
    # Everyone already in the sequence, so none waits for the launch draw.
    world.now = NOW - timedelta(hours=3)
    world.run()
    for uid in uids:
        world.redis.hset(f'wear_reactivation:state:{uid}', 'step', '1')
    world.now = NOW
    outcomes = world.run()
    steps = sum(count for name, count in outcomes.items() if name.partition(':')[0] in ('sent', 'control_held'))
    assert steps == 3 and outcomes[push.DAILY_CAP] == 2
    assert world.redis.get('wear_reactivation:day:2026-12-02') in ('3', '4')
    # Later ticks of the day read no owner.
    world.now = NOW + timedelta(minutes=15)
    before = len(world.reads)
    assert world.run()['daily_cap_reached'] == 1
    assert [read for read in world.reads[before:] if read.startswith('user:')] == []
    # The next day has room again.
    world.now = NOW + timedelta(days=1)
    assert sum(count for name, count in world.run().items() if name.partition(':')[0] in ('sent', 'control_held')) == 2


def test_the_launch_lets_in_a_share_of_every_time_zone(world: World) -> None:
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True, variant='on', payload='{"daily_cap": 40}')
    for n in range(100):
        world.add(f'la-{n:03d}', silent_hours=500, time_zone=LA)
        world.add(f'tokyo-{n:03d}', silent_hours=500, time_zone=TOKYO)
    # 10:05 in Tokyo, 01:05 UTC: the UTC day has just begun.
    world.now = datetime(2026, 12, 2, 1, 5, tzinfo=timezone.utc)
    tokyo = world.run()
    tokyo_steps = sum(count for name, count in tokyo.items() if name.partition(':')[0] in ('sent', 'control_held'))
    # About a fifth of each zone on a day with room for 40 of 200.
    assert 10 <= tokyo_steps <= 30 and tokyo['not_drawn_today'] == 100 - tokyo_steps
    assert tokyo[push.DAILY_CAP] == 0
    world.now = NOW
    la = world.run()
    la_steps = sum(count for name, count in la.items() if name.partition(':')[0] in ('sent', 'control_held'))
    assert 10 <= la_steps <= 30 and la[push.DAILY_CAP] == 0
    # Those left out wait for their next 10:00, and an owner already in the sequence is not drawn.
    assert world.next_at('la-000') in (NOW.replace(minute=0) + timedelta(days=1), None) or world.step('la-000') == 1
    waiting = [uid for uid in world.users if uid.startswith('la-') and world.step(uid) == 0]
    assert all(world.next_at(uid) == NOW.replace(minute=0) + timedelta(days=1) for uid in waiting)


def test_one_step_per_owner_per_local_day(world: World) -> None:
    world.add(TEST_UID, silent_hours=80)
    assert world.run()['sent:r1'] == 1
    # Even if the schedule were wrong, the day's claim holds.
    world.redis.zadd('wear_reactivation:next', {TEST_UID: NOW.timestamp()})
    world.now = NOW + timedelta(minutes=15)
    outcomes = world.run()
    assert outcomes['already_today'] == 1 and len(world.sent) == 1


# ------------------------------------------------------------------ the dry run


def test_a_dry_run_counts_and_takes_nothing(world: World, caplog) -> None:
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True)
    world.add(TEST_UID, silent_hours=80)
    world.add(CONTROL_UID, silent_hours=900)
    world.add('uid-off', silent_hours=80)
    world.users['uid-off']['notifications_enabled'] = False
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes['would_send:r1'] == 1 and outcomes['control_would_hold:r1'] == 1
    assert outcomes['notifications_off'] == 1
    assert world.sent == [] and world.events == []
    assert world.redis.keys('wear_reactivation:today:*') == world.redis.keys('wear_reactivation:assigned:*') == []
    assert world.redis.keys('wear_reactivation:day:*') == [] and world.redis.keys('users:*') == []
    assert world.step(TEST_UID) == 0
    assert 'wear_reactivation pass mode=dry_run daily_cap=3000 owners=3 ' in caplog.text
    # Counted once a day.
    world.now = NOW + timedelta(minutes=15)
    assert world.run()['would_send:r1'] == 0
    world.now = NOW + timedelta(days=1)
    assert world.run()['would_send:r1'] == 1
    # Turned on, the same owner gets the step.
    world.rule = FlagRule(push.REACTIVATION_FLAG_KEY, active=True, variant='on')
    world.now = NOW + timedelta(days=2)
    assert world.run()['sent:r1'] == 1


def test_the_log_names_no_account(world: World, caplog) -> None:
    world.add(TEST_UID, silent_hours=80)
    world.add(CONTROL_UID, silent_hours=80)
    world.accept = lambda event: event != push.RESULT_EVENT
    with caplog.at_level(logging.DEBUG):
        world.run()
    assert 'wear_reactivation pass mode=on' in caplog.text
    assert TEST_UID not in caplog.text and CONTROL_UID not in caplog.text
