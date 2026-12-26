"""The first-week daily silence push experiment: who is due, each arm's treatment, caps and outcomes."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest
import pytz

import utils.other.first_week_silence_push as push
import utils.other.silent_device_push as old_push
from database.notifications import DatedConversation, NewestConversation, SeenConversation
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
    ended_at: datetime, source: Optional[str] = 'omi', platform: Optional[str] = 'ios', recordings: Tuple[str, ...] = ()
) -> DatedConversation:
    return DatedConversation(ended_at, ended_at, source, platform, recordings)


def _local(days_ago: int, hour: int = 9, now: datetime = NOW) -> datetime:
    """``hour`` o'clock in Los Angeles, ``days_ago`` local days before ``now``."""
    day = now.astimezone(LA).date() - timedelta(days=days_ago)
    return LA.localize(datetime(day.year, day.month, day.day, hour)).astimezone(timezone.utc)


class World:
    """The reads and writes the pass makes, with a clock, so several days can be played."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = NOW
        self.marks = DeletionMarks(monkeypatch)
        self.users: Dict[str, Dict[str, Any]] = {}
        self.fresh: Dict[str, Optional[Dict[str, Any]]] = {}
        self.rows: Dict[str, List[DatedConversation]] = {}
        self.enrolled: set[str] = set()
        self.paired: set[str] = set()
        self.tokens: Dict[str, List[str]] = {}
        self.deleting: set[str] = set()
        self.today: Dict[str, datetime] = {}
        self.account_counts: Dict[str, int] = {}
        self.dues: Dict[str, Dict[int, Any]] = {}
        self.exposure_counts: Dict[str, int] = {}
        self.follows: Dict[str, Any] = {}
        self.outcome_index: Dict[str, int] = {}
        self.settled: set[str] = set()
        self.day_counts: Dict[str, int] = {}
        self.dry_counted: set[Tuple[str, str]] = set()
        # The 24 to 72 h push's claims (users:{uid}:silent_device_push), with their expiry.
        self.old_claims: Dict[str, datetime] = {}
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
        # Accounts on an active paid plan, which the 24 to 72 h pass reads.
        self.paying: set[str] = set()
        self.add(TEST_UID)

        async def run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
            return fn(*args)

        def signups(since: datetime, limit: int) -> list:
            self.reads.append('users')
            signed = [
                (uid, user)
                for uid, user in self.users.items()
                if isinstance(user.get('signup_platform_at'), datetime) and user['signup_platform_at'] >= since
            ]
            return signed[:limit]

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

        def fresh_user(uid: str) -> Optional[Dict[str, Any]]:
            if self.on_fresh_read is not None:
                self.on_fresh_read()
            return self.fresh[uid] if uid in self.fresh else self.users.get(uid)

        def claim_today(uid: str) -> bool:
            if claimed_today(uid):
                return False
            self.today[uid] = self.now + timedelta(seconds=push.claims.TODAY_TTL_SECONDS)
            return True

        def claimed_today(uid: str) -> bool:
            return uid in self.today and self.today[uid] > self.now

        def reserve_account_slot(uid: str, cap: int) -> bool:
            self.account_counts[uid] = self.account_counts.get(uid, 0) + 1
            return self.account_counts[uid] <= cap

        def reserve_daily_slot(day: str, cap: int) -> bool:
            self.day_counts[day] = self.day_counts.get(day, 0) + 1
            return self.day_counts[day] <= cap

        def settle(uid: str) -> bool:
            if uid in self.settled:
                return False
            self.settled.add(uid)
            return True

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

        def record_due(uid: str, epoch: int, arm: str, index: int, day: int) -> None:
            self.dues.setdefault(uid, {})[epoch] = push.claims.Due(arm, index, day)

        def record_exposure(uid: str, follow: Any, outcome_at: int) -> None:
            self.exposure_counts[uid] = self.exposure_counts.get(uid, 0) + 1
            self.follows[uid] = follow
            if uid not in self.outcome_index or outcome_at < self.outcome_index[uid]:
                self.outcome_index[uid] = outcome_at

        def outcomes_due(now_epoch: int, limit: int) -> List[str]:
            due = [uid for uid, at in self.outcome_index.items() if at <= now_epoch]
            return sorted(due, key=lambda uid: self.outcome_index[uid])[:limit]

        def dry_run_count_once(uid: str, local_date: str) -> bool:
            if (uid, local_date) in self.dry_counted:
                return False
            self.dry_counted.add((uid, local_date))
            return True

        def old_claimed(uid: str) -> bool:
            return uid in self.old_claims and self.old_claims[uid] > self.now

        def old_claim(uid: str, gap: int) -> bool:
            if old_claimed(uid):
                return False
            self.old_claims[uid] = self.now + timedelta(seconds=gap)
            return True

        def old_hold(uid: str, gap: int) -> None:
            self.old_claims[uid] = self.now + timedelta(seconds=gap)

        def old_claimed_within(uid: str, gap: int, within: int) -> bool:
            left = (self.old_claims[uid] - self.now).total_seconds() if uid in self.old_claims else 0
            return left > 0 and gap - left < within

        class _Client:
            pass

        monkeypatch.setattr(push, 'run_blocking', run_blocking)
        monkeypatch.setattr(push.summary_db, 'get_recent_signups', signups)
        monkeypatch.setattr(push.summary_db, 'get_summary_ready_user', fresh_user)
        monkeypatch.setattr(push.notification_db, 'get_conversations_from', conversations_from)
        monkeypatch.setattr(push.notification_db, 'get_newest_conversation', newest)
        monkeypatch.setattr(push.notification_db, 'iter_conversations_seen', conversations_seen)
        monkeypatch.setattr(
            push.notification_db, 'recording_relayed_by_phone_app', lambda uid, rid: uid in self.paired and bool(rid)
        )
        monkeypatch.setattr(push.notification_db, 'get_all_tokens', lambda uid, **_k: list(self.tokens.get(uid, [])))

        def capture_since(uid: str, silent_since: datetime, day_ago: datetime, now: datetime) -> Optional[str]:
            self.capture_reads.append((uid, silent_since, day_ago, now))
            return self.capture.get(uid)

        monkeypatch.setattr(push.notification_db, 'capture_since', capture_since)
        monkeypatch.setattr(push, 'account_deletion_blocks_user_work', lambda uid: uid in self.deleting)
        monkeypatch.setattr(push.claims, 'claim_today', claim_today)
        monkeypatch.setattr(push.claims, 'claimed_today', claimed_today)
        monkeypatch.setattr(push.claims, 'reserve_account_slot', reserve_account_slot)
        monkeypatch.setattr(push.claims, 'account_count', lambda uid: self.account_counts.get(uid, 0))
        monkeypatch.setattr(push.claims, 'record_due', record_due)
        monkeypatch.setattr(push.claims, 'pending_dues', lambda uid: dict(self.dues.get(uid, {})))
        monkeypatch.setattr(push.claims, 'exposure_count', lambda uid: self.exposure_counts.get(uid, 0))
        monkeypatch.setattr(push.claims, 'record_exposure', record_exposure)
        monkeypatch.setattr(push.claims, 'follow', lambda uid: self.follows.get(uid))
        monkeypatch.setattr(push.claims, 'outcomes_due', outcomes_due)
        monkeypatch.setattr(push.claims, 'schedule_outcomes', lambda uid, at: self.outcome_index.update({uid: at}))
        monkeypatch.setattr(push.claims, 'drop_outcomes', lambda uid: self.outcome_index.pop(uid, None))
        monkeypatch.setattr(push.claims, 'unsettle_account', lambda uid: self.settled.discard(uid))
        monkeypatch.setattr(push.claims, 'dry_run_count_once', dry_run_count_once)
        # The 24 to 72 h push's claims module, shared by both passes.
        monkeypatch.setattr(old_push.claims, 'account_claimed', old_claimed)
        monkeypatch.setattr(old_push.claims, 'claim_account', old_claim)
        monkeypatch.setattr(old_push.claims, 'hold_account', old_hold, raising=False)
        monkeypatch.setattr(old_push.claims, 'claimed_within', old_claimed_within)
        monkeypatch.setattr(
            push.claims, 'take_due', lambda uid, epoch: self.dues.get(uid, {}).pop(epoch, None) is not None
        )
        monkeypatch.setattr(push.claims, 'account_settled', lambda uid: uid in self.settled)
        monkeypatch.setattr(push.claims, 'settle_account', settle)
        monkeypatch.setattr(push.claims, 'reserve_daily_slot', reserve_daily_slot)
        monkeypatch.setattr(push.claims, 'daily_count', lambda day: self.day_counts.get(day, 0))
        monkeypatch.setattr(push, 'dispatch_notification', dispatch)
        monkeypatch.setattr(push, 'emit_product_event', emit)
        monkeypatch.setattr(push, 'get_server_posthog_client', lambda event='': _Client() if self.posthog else None)
        monkeypatch.setattr(
            push.omi_flags, 'resolve', lambda key, uid: Resolved(uid in self.enrolled) if key == push.FLAG_KEY else None
        )
        monkeypatch.setenv(push.MODE_ENV, 'on')

        # The 24 to 72 h pass over the same accounts, conversations, tokens and transport.
        def paid(uid: str) -> Dict[str, Any]:
            period_end = int((self.now + timedelta(days=20)).timestamp())
            return {**self.users[uid], 'subscription': {'plan': 'unlimited_v2', 'current_period_end': period_end}}

        monkeypatch.setattr(old_push, 'run_blocking', run_blocking)
        monkeypatch.setattr(
            old_push.notification_db, 'get_paid_plan_users', lambda limit: [(uid, paid(uid)) for uid in self.paying]
        )
        monkeypatch.setattr(
            old_push.notification_db, 'get_silent_device_user', lambda uid: paid(uid) if uid in self.paying else None
        )
        monkeypatch.setattr(old_push.claims, 'reserve_daily_slot', lambda day, cap: True)
        monkeypatch.setattr(old_push.claims, 'daily_count', lambda day: 0)
        monkeypatch.setattr(old_push, 'account_deletion_blocks_user_work', lambda uid: uid in self.deleting)
        monkeypatch.setattr(old_push, 'dispatch_notification', dispatch)
        monkeypatch.setenv(old_push.MODE_ENV, 'on')

    def add(
        self, uid: str, first_days_ago: int = 1, enrolled: bool = True, signup_days_ago: Optional[int] = None
    ) -> None:
        """A new owner whose first pendant conversation ended at 09:00 local, that many days ago, and
        who first signed in to the app the day before it (or ``signup_days_ago``)."""
        signup = _local(first_days_ago + 1 if signup_days_ago is None else signup_days_ago, hour=8, now=self.now)
        self.users[uid] = {'time_zone': 'America/Los_Angeles', 'fcm_token': 'legacy', 'signup_platform_at': signup}
        self.rows[uid] = [_row(_local(first_days_ago, now=self.now))]
        self.tokens[uid] = [f'token-{uid}']
        if enrolled:
            self.enrolled.add(uid)

    def run(self, at: Optional[datetime] = None) -> Any:
        if at is not None:
            self.now = at
        return asyncio.run(push.run_first_week_silence_push(self.now))

    def tick(self, at: datetime) -> Tuple[Any, Any]:
        """One job tick: the 24 to 72 h pass, then this one, as ``_run_push_passes`` orders them."""
        self.now = at
        return asyncio.run(old_push.run_silent_device_push(at)), asyncio.run(push.run_first_week_silence_push(at))

    def exposures(self) -> List[Tuple[str, str]]:
        return [(uid, p['$feature_flag_response']) for uid, event, p in self.events if event == push.EXPOSURE_EVENT]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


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


def test_off_reads_nothing_and_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(push.MODE_ENV)
    assert world.run() is None
    assert world.reads == [] and world.sent == [] and world.events == [] and world.today == {}


def test_dry_run_logs_who_would_be_due_and_writes_nothing(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.add(CONTROL_UID, enrolled=False)
    world.enrolled.clear()  # no rule in the flag store: a dry run still sizes everyone
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.WOULD_SEND] == 2
    assert world.sent == [] and world.events == []
    assert world.today == {} and world.account_counts == {} and world.day_counts == {} and world.dues == {}
    assert world.exposure_counts == {} and world.outcome_index == {} and world.old_claims == {}
    # Its only write is its own de-dup key.
    assert world.dry_counted == {(TEST_UID, '2026-12-02'), (CONTROL_UID, '2026-12-02')}
    assert f'first_week_silence_push dry_run would_send uid={TEST_UID} day=1 arm=test enrolled=False' in caplog.text
    assert (
        f'first_week_silence_push dry_run would_send uid={CONTROL_UID} day=1 arm=control enrolled=False' in caplog.text
    )
    assert (
        'first_week_silence_push pass mode=dry_run signups=2 in_hour=2 due=2 connected_no_conversation=0 sent=0'
        in caplog.text
    )


def test_dry_run_counts_each_due_moment_once_per_local_day(world: World, monkeypatch: pytest.MonkeyPatch):
    """An account the first tick of its hour did not reach (the pass's budget) is still counted."""
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    assert world.run(NOW + timedelta(minutes=15))[push.WOULD_SEND] == 1
    assert world.run(NOW + timedelta(minutes=30))[push.WOULD_SEND_REPEAT] == 1
    assert world.run(NOW + timedelta(days=1))[push.WOULD_SEND] == 1


def test_dry_run_counts_an_account_the_budget_deferred_on_the_first_tick(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    monkeypatch.setattr(push, 'PASS_BUDGET_SECONDS', -1.0)
    assert world.run()['deferred_budget'] == 1
    monkeypatch.setattr(push, 'PASS_BUDGET_SECONDS', 60.0)
    assert world.run(NOW + timedelta(minutes=15))[push.WOULD_SEND] == 1


def test_on_without_posthog_runs_nothing(world: World, caplog):
    world.posthog = False
    with caplog.at_level(logging.ERROR):
        outcomes = world.run()
    assert outcomes == {'posthog_unconfigured': 1}
    assert world.reads == [] and world.sent == []
    assert 'first_week_silence_push pass mode=on skipped reason=posthog_unconfigured' in caplog.text


# ------------------------------------------------------------------ the arms


def test_arms_are_stable_halves():
    arms = [push.arm_for(f'account-{n}') for n in range(4000)]
    assert arms == [push.arm_for(f'account-{n}') for n in range(4000)]
    assert 0.46 < arms.count(push.TEST) / len(arms) < 0.54
    assert set(arms) == {push.CONTROL, push.TEST}


def test_an_account_the_rule_does_not_enroll_is_left_alone(world: World):
    world.enrolled.clear()
    assert world.run()['not_enrolled'] == 1
    assert world.reads == ['users'] and world.sent == [] and world.events == []
    assert push.arm(TEST_UID) is None


def test_test_arm_gets_the_push_that_opens_the_device_page(world: World, caplog):
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.SENT] == 1
    (intent,) = world.sent
    assert intent.user_id == TEST_UID
    assert intent.title == 'Omi heard nothing yesterday'
    assert intent.body == "Put it on today. Tap to check it's connected."
    assert intent.kind is NotificationKind.SILENT_DEVICE
    assert dict(intent.data) == {'type': 'silent_device', 'navigate_to': '/settings/device'}
    assert world.exposures() == [(TEST_UID, 'test')]
    assert f'first_week_silence_push sent uid={TEST_UID} day=1' in caplog.text
    assert (
        'first_week_silence_push pass mode=on signups=1 in_hour=1 due=1 connected_no_conversation=0 sent=1'
        in caplog.text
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
    # The same claims as the test arm: its day, its week and the day's cap.
    assert CONTROL_UID in world.today and world.account_counts[CONTROL_UID] == 1
    assert world.day_counts == {'2026-12-02': 2}
    assert f'first_week_silence_push would_send uid={CONTROL_UID} day=1 arm=control' in caplog.text
    assert 'due=2 connected_no_conversation=0 sent=1' in caplog.text


def test_exposure_names_the_flag_and_the_arm_for_posthog(world: World):
    world.run()
    ((uid, event, properties),) = world.events
    assert (uid, event) == (TEST_UID, '$feature_flag_called')
    assert properties == {
        '$feature_flag': 'first-week-daily-silence-push',
        '$feature_flag_response': 'test',
        '$feature/first-week-daily-silence-push': 'test',
        'day': 1,
        'due_index': 1,
        'first_due': True,
    }


# ------------------------------------------------------------------ the first week


@pytest.mark.parametrize(
    'first_days_ago, outcome', [(0, 'first_day'), (1, push.SENT), (7, push.SENT), (8, 'after_first_week')]
)
def test_only_days_one_to_seven_are_due(world: World, first_days_ago: int, outcome: str):
    world.add(TEST_UID, first_days_ago=first_days_ago)
    assert world.run()[outcome] == 1
    assert len(world.sent) == (1 if outcome == push.SENT else 0)


def test_a_day_with_a_conversation_sends_nothing(world: World):
    world.add(TEST_UID, first_days_ago=3)
    world.rows[TEST_UID].append(_row(NOW - timedelta(hours=5), source='phone'))
    assert world.run()['recorded_recently'] == 1
    assert world.sent == [] and world.events == [] and world.today == {}


def test_silence_is_twenty_four_hours_since_the_last_conversation_ended(world: World):
    world.add(TEST_UID, first_days_ago=3)
    world.rows[TEST_UID].append(_row(NOW - timedelta(hours=24, minutes=1)))
    assert world.run()[push.SENT] == 1


def test_one_per_local_day(world: World):
    assert world.run()[push.SENT] == 1
    assert world.run(NOW + timedelta(minutes=15))['already_today'] == 1
    assert world.run(NOW + timedelta(minutes=45))['already_today'] == 1
    assert len(world.sent) == 1 and len(world.exposures()) == 1


@pytest.mark.parametrize('uid', [TEST_UID, CONTROL_UID])
def test_six_at_most_in_the_week_and_none_after_day_seven(world: World, uid: str):
    world.users.clear()
    world.add(uid)
    days = [world.run(NOW + timedelta(days=n)) for n in range(9)]
    due = push.SENT if uid == TEST_UID else push.CONTROL_DUE
    assert [day[due] for day in days] == [1, 1, 1, 1, 1, 1, 0, 0, 0]
    assert days[6]['week_cap'] == 1
    assert days[7]['after_first_week'] == 1
    assert len(world.sent) == (6 if uid == TEST_UID else 0)
    assert len(world.exposures()) == 6


def test_the_first_pendant_conversation_starts_the_week_not_an_earlier_phone_one(world: World):
    world.rows[TEST_UID] = [_row(_local(12), source='phone'), _row(_local(9), source='omi', platform=None)]
    world.rows[TEST_UID].append(_row(_local(2)))
    assert world.run()[push.SENT] == 1
    assert world.events[0][2]['day'] == 2


def test_an_account_with_no_proven_pendant_conversation_gets_nothing(world: World):
    world.rows[TEST_UID] = [_row(_local(2), source='desktop', platform='macos'), _row(_local(2), platform='macos')]
    assert world.run()['no_pendant_conversation'] == 1
    # A client that names no source is tagged omi: without the phone app's word it proves nothing.
    world.rows[TEST_UID] = [_row(_local(2), platform=None, recordings=('rec-1',))]
    assert world.run()['no_pendant_conversation'] == 1
    assert world.sent == [] and world.events == []


def test_a_server_cut_conversation_is_proven_by_its_recordings(world: World):
    world.rows[TEST_UID] = [_row(_local(2), platform=None, recordings=('rec-1', 'rec-2'))]
    world.paired.add(TEST_UID)
    assert world.run()[push.SENT] == 1


# ------------------------------------------------------------------ the safety rules


@pytest.mark.parametrize('hour', [0, 7, 9, 11, 21, 22, 23])
def test_nothing_outside_the_ten_o_clock_hour(world: World, hour: int):
    at = LA.localize(datetime(2026, 12, 2, hour, 30)).astimezone(timezone.utc)
    assert world.run(at)['not_send_hour'] == 1
    assert world.reads == ['users'] and world.sent == []


@pytest.mark.parametrize('time_zone', [None, '', 'Mars/Olympus', 5])
def test_no_usable_time_zone_gets_nothing(world: World, time_zone: Any):
    world.users[TEST_UID]['time_zone'] = time_zone
    assert world.run()['time_zone_unknown'] == 1
    assert world.reads == ['users'] and world.sent == []


def test_notifications_off_gets_nothing_and_is_not_exposed(world: World):
    world.users[TEST_UID]['notifications_enabled'] = False
    assert world.run()['notifications_off'] == 1
    assert world.sent == [] and world.events == [] and world.today == {}


def test_account_deletion_marker_blocks_it(world: World):
    world.deleting.add(TEST_UID)
    assert world.run()['account_deletion'] == 1
    assert world.sent == [] and world.events == []


def test_no_push_token_gets_nothing(world: World):
    world.tokens[TEST_UID] = []
    assert world.run()['no_push_token'] == 1
    assert world.sent == [] and world.events == []


def test_the_account_is_read_again_before_the_due_moment(world: World):
    world.fresh[TEST_UID] = {'time_zone': 'America/Los_Angeles', 'notifications_enabled': False}
    assert world.run()['notifications_off'] == 1
    world.fresh[TEST_UID] = {'time_zone': 'Europe/Berlin'}
    assert world.run()['not_send_hour'] == 1
    world.fresh[TEST_UID] = None
    assert world.run()['time_zone_unknown'] == 1
    assert world.sent == [] and world.events == [] and world.today == {}


def test_a_pass_past_its_cutoff_takes_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(push._PassClock, 'admission_time', lambda _self: None)
    assert world.run()[push.PAST_CUTOFF] == 1
    assert world.sent == [] and world.events == [] and world.today == {}


def test_the_daily_cap_counts_both_arms_and_stops_the_pass(world: World, monkeypatch: pytest.MonkeyPatch):
    world.add(CONTROL_UID)
    _write_rule(monkeypatch, daily_cap=1)
    outcomes = world.run()
    assert outcomes[push.SENT] + outcomes[push.CONTROL_DUE] == 1 and outcomes[push.DAILY_CAP] == 1
    assert len(world.exposures()) == 1
    # The day is full: the next tick reads nobody.
    world.reads.clear()
    assert world.run(NOW + timedelta(minutes=15)) == {'daily_cap_reached': 1}
    assert world.reads == []


def test_the_cap_starts_at_two_thousand():
    assert push.MAX_DUE_PER_DAY == 2000 and push.MAX_PER_WEEK == 6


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
    assert f'first_week_silence_push failed uid={CONTROL_UID} error_type=RuntimeError' in caplog.text


def test_same_hour_quiet_hours_and_tap_target_as_the_24h_push():
    assert push.SEND_LOCAL_HOUR == old_push.SEND_LOCAL_HOUR
    assert (push.QUIET_HOURS_START, push.QUIET_HOURS_END) == (old_push.QUIET_HOURS_START, old_push.QUIET_HOURS_END)
    assert push.PUSH_DATA == old_push.PUSH_DATA
    for text in (push.PUSH_TITLE, push.PUSH_BODY):
        assert '—' not in text and '–' not in text


# ------------------------------------------------------------------ never both pushes


def test_the_daily_rule_owns_a_test_arm_account_it_serves_today(world: World, monkeypatch: pytest.MonkeyPatch):
    assert push.handles(TEST_UID, NOW) is True
    world.add(CONTROL_UID)
    assert push.handles(CONTROL_UID, NOW) is False
    world.add('uid-out', enrolled=False)
    assert push.handles('uid-out', NOW) is False
    # After day 7 the 24 to 72 h push applies again.
    world.add(TEST_UID, first_days_ago=8)
    assert push.handles(TEST_UID, NOW) is False
    world.add(TEST_UID, first_days_ago=7)
    assert push.handles(TEST_UID, NOW) is True
    # Taken by this rule today: owned whatever else is read.
    world.rows[TEST_UID] = []
    assert push.handles(TEST_UID, NOW) is False
    world.today[TEST_UID] = NOW + timedelta(hours=1)
    assert push.handles(TEST_UID, NOW) is True
    for value in ('dry_run', 'off'):
        monkeypatch.setenv(push.MODE_ENV, value)
        assert push.handles(TEST_UID, NOW) is False


def test_the_24h_push_skips_an_account_the_daily_rule_owns(world: World, monkeypatch: pytest.MonkeyPatch):
    """The 24 to 72 h pass, with a paying test-arm owner in its first week who is silent for 30 hours."""
    sent: List[Any] = []
    claimed: List[str] = []
    user = {
        'subscription': {
            'plan': 'unlimited_v2',
            'status': 'active',
            'current_period_end': int((NOW + timedelta(days=20)).timestamp()),
        },
        'time_zone': 'America/Los_Angeles',
        'fcm_token': 'legacy',
    }

    async def run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
        return fn(*args)

    def dispatch(intent: Any) -> NotificationDispatchOutcome:
        sent.append(intent)
        return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=1)

    monkeypatch.setattr(old_push, 'run_blocking', run_blocking)
    monkeypatch.setattr(old_push.notification_db, 'get_paid_plan_users', lambda limit: [(TEST_UID, user)])
    monkeypatch.setattr(old_push.notification_db, 'get_silent_device_user', lambda uid: user)
    monkeypatch.setattr(old_push.claims, 'account_claimed', lambda uid: False)
    monkeypatch.setattr(old_push.claims, 'claim_account', lambda uid, gap: claimed.append(uid) or True)
    monkeypatch.setattr(old_push.claims, 'reserve_daily_slot', lambda day, cap: True)
    monkeypatch.setattr(old_push.claims, 'daily_count', lambda day: 0)
    monkeypatch.setattr(old_push, 'dispatch_notification', dispatch)
    monkeypatch.setenv(old_push.MODE_ENV, 'on')
    world.rows[TEST_UID] = [_row(NOW - timedelta(hours=30))]

    outcomes = asyncio.run(old_push.run_silent_device_push(NOW))
    assert outcomes['first_week_rule'] == 1 and sent == [] and claimed == []

    # The control arm, and everyone while the experiment is not on, keep the 24 to 72 h push.
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    assert asyncio.run(old_push.run_silent_device_push(NOW))[old_push.SENT] == 1
    assert [intent.source for intent in sent] == ['silent_device_push']


# ------------------------------------------------------------------ outcomes


def _events(world: World, name: str) -> List[Dict[str, Any]]:
    return [properties for _uid, event, properties in world.events if event == name]


def test_the_24h_outcome_is_read_a_day_after_its_window_with_a_visible_conversation_first(world: World):
    world.add(CONTROL_UID)
    world.run()
    # The test-arm account puts its Omi on three hours later; the control account does not.
    world.rows[TEST_UID].append(_row(NOW + timedelta(hours=3)))
    world.run(NOW + timedelta(days=1))
    assert _events(world, push.DAY_RECORDED_EVENT) == []
    world.run(NOW + timedelta(days=2))
    reported = {uid: properties for uid, event, properties in world.events if event == push.DAY_RECORDED_EVENT}
    assert reported[TEST_UID] == {
        '$feature/first-week-daily-silence-push': 'test',
        'visible_conversation_within_24h': True,
        'recorded_within_24h': True,
        'rows_truncated': False,
        'day': 1,
        'due_index': 1,
        'first_due': True,
    }
    assert reported[CONTROL_UID]['recorded_within_24h'] is False
    assert reported[CONTROL_UID]['visible_conversation_within_24h'] is False
    assert reported[CONTROL_UID]['$feature/first-week-daily-silence-push'] == 'control'
    # Reported once.
    world.run(NOW + timedelta(days=3))
    assert len([1 for uid, event, _p in world.events if uid == TEST_UID and event == push.DAY_RECORDED_EVENT]) == 1


def test_a_conversation_later_than_24_hours_does_not_count(world: World):
    world.run()
    world.rows[TEST_UID].append(_row(NOW + timedelta(hours=25)))
    world.run(NOW + timedelta(days=2))
    assert _events(world, push.DAY_RECORDED_EVENT)[0]['recorded_within_24h'] is False


def test_a_row_that_lands_after_the_window_closed_still_counts(world: World):
    world.run()
    world.run(NOW + timedelta(days=1, minutes=5))
    # An offline upload the next day brings a conversation from inside the window.
    world.rows[TEST_UID].append(_row(NOW + timedelta(hours=20)))
    world.run(NOW + timedelta(days=2))
    assert _events(world, push.DAY_RECORDED_EVENT)[0]['visible_conversation_within_24h'] is True


def test_a_hidden_recording_row_counts_as_recorded_but_not_as_a_visible_conversation(world: World):
    world.run()
    world.rows[TEST_UID].append(_row(NOW + timedelta(hours=3)))
    world.hidden.add((TEST_UID, NOW + timedelta(hours=3)))
    world.run(NOW + timedelta(days=2))
    (reported,) = _events(world, push.DAY_RECORDED_EVENT)
    assert reported['recorded_within_24h'] is True and reported['visible_conversation_within_24h'] is False
    assert reported['rows_truncated'] is False


def test_the_24h_read_stops_at_the_first_visible_conversation(world: World):
    world.run()
    for hours in (1, 2, 3):
        world.rows[TEST_UID].append(_row(NOW + timedelta(hours=hours), source='desktop'))
    world.hidden.add((TEST_UID, NOW + timedelta(hours=1)))
    world.seen_rows = 0
    world.run(NOW + timedelta(days=2))
    (reported,) = _events(world, push.DAY_RECORDED_EVENT)
    # Any source counts for this rule; the hidden row, then the visible one, and no further.
    assert reported['visible_conversation_within_24h'] is True and world.seen_rows == 2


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
    world.run()
    world.accept = lambda event: event != push.DAY_RECORDED_EVENT
    world.run(NOW + timedelta(days=2))
    # Day 1's outcome is still owed, next to day 3's own due moment, and looked at again in an hour.
    assert len(world.dues[TEST_UID]) == 2
    assert world.outcome_index[TEST_UID] >= int((NOW + timedelta(days=2, hours=1)).timestamp())
    world.accept = lambda event: True
    world.run(NOW + timedelta(days=2, hours=1, minutes=1))
    assert len(_events(world, push.DAY_RECORDED_EVENT)) == 1 and len(world.dues[TEST_UID]) == 1


def test_day_sixteen_reports_the_days_with_a_conversation_and_settles_the_account(world: World):
    world.run()  # day 1: due, so the account is in the experiment
    first = world.rows[TEST_UID][0]
    # Conversations on days 2, 2, 5 and 14, one on day 0 and one on day 15: three days count.
    for days, hour in ((2, 12), (2, 15), (5, 12), (14, 20), (0, 12), (15, 8)):
        world.rows[TEST_UID].append(_row(first.created_at + timedelta(days=days, hours=hour - 9)))
    # Day 15: the 14 days are over, but a day's late rows may still land.
    world.run(NOW + timedelta(days=14))
    assert _events(world, push.RECORDING_DAYS_EVENT) == []
    world.run(NOW + timedelta(days=15))
    (properties,) = _events(world, push.RECORDING_DAYS_EVENT)
    assert properties == {
        '$feature/first-week-daily-silence-push': 'test',
        'days_with_conversation': 3,
        'rows_truncated': False,
    }
    assert TEST_UID in world.settled
    world.reads.clear()
    assert world.run(NOW + timedelta(days=16))['settled'] == 1
    assert world.reads == ['users'] and len(_events(world, push.RECORDING_DAYS_EVENT)) == 1


def test_an_account_that_was_never_due_reports_no_day_fourteen_outcome(world: World):
    world.add(TEST_UID, first_days_ago=15)
    assert world.run()['past_window'] == 1
    assert world.events == [] and TEST_UID in world.settled


# ------------------------------------------------------------------ the job's entry


def test_the_job_entry_needs_the_run_lock(world: World):
    asyncio.run(push.run_first_week_silence_pass(False))
    assert world.reads == []
    asyncio.run(push.run_first_week_silence_pass(True))
    assert world.reads[0] == 'users'


def test_the_job_entry_gives_up_on_a_pass_that_hangs(monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'on')

    async def hanging(now: Any = None) -> None:
        await asyncio.Event().wait()  # never set: only the timeout ends it

    monkeypatch.setattr(push, 'run_first_week_silence_push', hanging)
    monkeypatch.setattr(push, 'PASS_TIMEOUT_SECONDS', 0.5)

    async def bounded() -> bool:
        return await asyncio.wait_for(push.run_first_week_silence_pass(True), timeout=5)

    with caplog.at_level(logging.ERROR):
        assert asyncio.run(bounded()) is True
    assert 'first_week_silence_push pass failed error_type=TimeoutError' in caplog.text


def test_a_failing_pass_does_not_escape_the_job_entry(monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')

    async def failing(now: Any = None) -> None:
        raise RuntimeError('firestore down')

    monkeypatch.setattr(push, 'run_first_week_silence_push', failing)
    with caplog.at_level(logging.ERROR):
        # Failed, not timed out: the job's next pass runs.
        assert asyncio.run(push.run_first_week_silence_pass(True)) is False
    assert 'first_week_silence_push pass failed error_type=RuntimeError' in caplog.text


# ------------------------------------------------------------------ the Redis claims, on fakeredis


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> Any:
    import fakeredis

    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(push.claims.redis_db, 'r', client)
    return client


def test_the_day_claim_is_taken_once_and_lasts_twenty_hours(fake_redis: Any):
    claims = push.claims
    assert not claims.claimed_today('u1')
    assert [claims.claim_today('u1'), claims.claim_today('u1'), claims.claim_today('u2')] == [True, False, True]
    assert claims.claimed_today('u1')
    assert 19.9 * 3600 < fake_redis.ttl('first_week_silence_push:today:u1') <= 20 * 3600


def test_an_account_has_at_most_six_due_moments(fake_redis: Any):
    claims = push.claims
    assert [claims.reserve_account_slot('u1', 6) for _ in range(8)] == [True] * 6 + [False] * 2
    assert claims.account_count('u1') == 8 and claims.account_count('u2') == 0
    assert 29.9 < fake_redis.ttl('first_week_silence_push:account:u1') / 86400 <= 30


def test_a_due_moment_waits_for_its_outcome_and_is_taken_once(fake_redis: Any):
    claims = push.claims
    claims.record_due('u1', 1764698700, 'test', 1, 1)
    claims.record_due('u1', 1764785100, 'control', 2, 3)
    assert claims.pending_dues('u1') == {1764698700: ('test', 1, 1), 1764785100: ('control', 2, 3)}
    assert [claims.take_due('u1', 1764698700), claims.take_due('u1', 1764698700)] == [True, False]
    assert claims.pending_dues('u1') == {1764785100: ('control', 2, 3)} and claims.pending_dues('u2') == {}
    assert 29.9 < fake_redis.ttl('first_week_silence_push:due:u1') / 86400 <= 30


def test_an_account_is_settled_once(fake_redis: Any):
    claims = push.claims
    assert not claims.account_settled('u1')
    assert [claims.settle_account('u1'), claims.settle_account('u1')] == [True, False]
    assert claims.account_settled('u1') and not claims.account_settled('u2')


def test_the_daily_cap_refuses_past_it(fake_redis: Any):
    claims = push.claims
    assert [claims.reserve_daily_slot('2026-12-02', 2) for _ in range(4)] == [True, True, False, False]
    assert claims.daily_count('2026-12-02') == 4 and claims.daily_count('2026-12-03') == 0
    assert 1.9 < fake_redis.ttl('first_week_silence_push:day:2026-12-02') / 86400 <= 2


def test_a_redis_error_is_not_a_claim(monkeypatch: pytest.MonkeyPatch):
    class Broken:
        def __getattr__(self, name: str) -> Any:
            raise ConnectionError('redis down')

    monkeypatch.setattr(push.claims.redis_db, 'r', Broken())
    for call in (
        lambda: push.claims.claim_today('u1'),
        lambda: push.claims.reserve_daily_slot('2026-12-02', 1),
        lambda: push.claims.daily_count('2026-12-02'),
    ):
        with pytest.raises(ConnectionError):
            call()


# ------------------------------------------------------------------ the Firestore read


class _Doc:
    def __init__(self, doc_id: str, fields: Dict[str, Any]) -> None:
        self.id, self._fields = doc_id, fields

    def to_dict(self) -> Dict[str, Any]:
        return dict(self._fields)


class _Conversations:
    """users/{uid}/conversations as a query that records what was asked of it."""

    def __init__(self, docs: List[_Doc]) -> None:
        self._docs, self.calls = docs, []  # type: ignore[var-annotated]

    def collection(self, _name: str) -> '_Conversations':
        return self

    def document(self, _uid: str) -> '_Conversations':
        return self

    def where(self, *, filter: Any) -> '_Conversations':
        self.calls.append(('where', filter.field_path, filter.op_string, filter.value))
        return self

    def order_by(self, field: str) -> '_Conversations':
        self.calls.append(('order_by', field))
        return self

    def limit(self, count: int) -> '_Conversations':
        self.calls.append(('limit', count))
        return self

    def select(self, fields: List[str]) -> '_Conversations':
        self.calls.append(('select', tuple(fields)))
        return self

    def stream(self) -> Any:
        docs = sorted(self._docs, key=lambda doc: doc._fields['created_at'])
        for call in self.calls:
            if call[0] == 'where':
                docs = [doc for doc in docs if doc._fields['created_at'] >= call[3]]
            elif call[0] == 'limit':
                docs = docs[: call[1]]
        return iter(docs)


def test_conversations_are_read_oldest_first_from_a_moment_on():
    from database.notifications import get_conversations_from

    docs = [
        _Doc('c', {'created_at': NOW - timedelta(hours=1), 'source': 'omi', 'client_platform': 'ios'}),
        _Doc('a', {'created_at': NOW - timedelta(hours=3), 'finished_at': NOW - timedelta(hours=2), 'source': 'phone'}),
        _Doc('b', {'created_at': NOW - timedelta(hours=2)}),
    ]
    client = _Conversations(docs)
    rows = get_conversations_from('u1', None, 2, firestore_client=client)
    assert [row.created_at for row in rows] == [NOW - timedelta(hours=3), NOW - timedelta(hours=2)]
    assert rows[0].last_activity_at == NOW - timedelta(hours=2) and rows[0].source == 'phone'
    assert [call[0] for call in client.calls] == ['order_by', 'limit', 'select']
    client = _Conversations(docs)
    rows = get_conversations_from('u1', NOW - timedelta(hours=2), 5, firestore_client=client)
    assert [row.created_at for row in rows] == [NOW - timedelta(hours=2), NOW - timedelta(hours=1)]
    assert client.calls[0] == ('where', 'created_at', '>=', NOW - timedelta(hours=2))


# ------------------------------------------------------------------ never neither push


@pytest.mark.parametrize(
    'case',
    [
        'signup_outside_window',
        'no_signup_field',
        'week_crosses_window',
        'posthog_unconfigured',
        'daily_cap_full',
        'week_cap_used',
    ],
)
def test_a_test_arm_account_the_daily_pass_will_not_serve_keeps_the_24h_push(world: World, case: str):
    """A paying test-arm owner on day 2 of its first pendant week, silent for 49 hours."""
    world.paying.add(TEST_UID)
    world.add(TEST_UID, first_days_ago=2)
    if case == 'signup_outside_window':
        world.add(TEST_UID, first_days_ago=2, signup_days_ago=40)
    elif case == 'no_signup_field':
        del world.users[TEST_UID]['signup_platform_at']
    elif case == 'week_crosses_window':
        # First sign-in 27 days before the first pendant conversation: day 2 is past the 28 days.
        world.add(TEST_UID, first_days_ago=2, signup_days_ago=29)
    elif case == 'posthog_unconfigured':
        world.posthog = False
    elif case == 'daily_cap_full':
        world.day_counts['2026-12-02'] = push.MAX_DUE_PER_DAY
    else:
        world.account_counts[TEST_UID] = push.MAX_PER_WEEK
    old, _new = world.tick(NOW)
    assert old[old_push.SENT] == 1 and old['first_week_rule'] == 0
    assert [intent.source for intent in world.sent] == ['silent_device_push']


@pytest.mark.parametrize('record', ['upload_arrived', 'upload_unfinished', 'listen_session'])
def test_audio_that_reached_the_server_without_a_conversation_is_no_due_moment_in_either_arm(
    world: World, record: str, caplog
):
    world.add(TEST_UID, first_days_ago=2)
    world.add(CONTROL_UID, first_days_ago=2)
    world.capture = {TEST_UID: record, CONTROL_UID: record}
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[f'connected_{record}'] == 2
    assert world.sent == [] and world.events == [] and world.dues == {}
    assert 'due=0 connected_no_conversation=2 sent=0' in caplog.text
    # The read spans the silence since the newest conversation and the last 24 hours.
    uid, silent_since, day_ago, now = world.capture_reads[0]
    assert silent_since == world.rows[uid][-1].last_activity_at and day_ago == NOW - push.SILENT_AFTER and now == NOW


def test_a_connected_test_arm_account_keeps_the_24h_push(world: World):
    world.paying.add(TEST_UID)
    world.add(TEST_UID, first_days_ago=2)
    world.capture = {TEST_UID: 'upload_unfinished'}
    assert push.handles(TEST_UID, NOW) is False
    old, new = world.tick(NOW)
    assert old[old_push.SENT] == 1 and old['first_week_rule'] == 0 and new['connected_upload_unfinished'] == 1
    assert [intent.source for intent in world.sent] == ['silent_device_push']


def test_a_test_arm_account_the_daily_pass_serves_gets_only_its_push(world: World):
    world.paying.add(TEST_UID)
    world.add(TEST_UID, first_days_ago=2)
    old, new = world.tick(NOW)
    assert old['first_week_rule'] == 1 and new[push.SENT] == 1
    assert [intent.source for intent in world.sent] == ['first_week_silence_push']


def test_no_24h_push_within_seven_days_of_a_daily_push(world: World):
    """Six daily pushes, a recording on day 6, then 43 hours of silence on day 8: no seventh push."""
    world.paying.add(TEST_UID)
    for n in range(9):
        world.tick(NOW + timedelta(days=n))
        if n == 5:
            world.rows[TEST_UID].append(_row(NOW + timedelta(days=5, hours=5)))
    assert [intent.source for intent in world.sent] == ['first_week_silence_push'] * 6
    # Day 8 and 9 are inside the 7 days from the day-6 push.
    assert world.old_claims[TEST_UID] > NOW + timedelta(days=11)


def test_the_old_push_gap_is_the_24h_push_gap():
    assert push.OLD_PUSH_GAP == old_push.MIN_GAP


def test_no_push_on_a_day_another_wear_push_went(world: World):
    """A trial lesson or a reactivation step whose rule sends it before 10:00 went an hour ago:
    this rule could not hold it back, so it sends nothing. Still a due moment in both arms."""
    world.add(TEST_UID, first_days_ago=2)
    world.old_claims[TEST_UID] = NOW - timedelta(hours=1) + push.OLD_PUSH_GAP
    outcomes = asyncio.run(push.run_first_week_silence_push(NOW))
    assert outcomes[push.OTHER_PUSH_SENT_TODAY] == 1 and world.sent == []
    assert world.exposure_counts == {TEST_UID: 1}
    # One that went the day before does not stop the next day's push.
    world.now = NOW + timedelta(days=1)
    world.old_claims[TEST_UID] = NOW + push.OLD_PUSH_GAP
    assert asyncio.run(push.run_first_week_silence_push(world.now))[push.SENT] == 1
    assert push.OTHER_PUSH_TODAY == timedelta(hours=20)


# ------------------------------------------------------------------ the first due moment


def test_each_due_moment_carries_its_index_and_the_first_is_marked(world: World):
    for n in range(3):
        world.run(NOW + timedelta(days=n))
    exposures = _events(world, push.EXPOSURE_EVENT)
    assert [(p['due_index'], p['first_due'], p['day']) for p in exposures] == [
        (1, True, 1),
        (2, False, 2),
        (3, False, 3),
    ]
    world.run(NOW + timedelta(days=3))
    recorded = _events(world, push.DAY_RECORDED_EVENT)
    assert [(p['due_index'], p['first_due'], p['day']) for p in recorded] == [(1, True, 1), (2, False, 2)]


# ------------------------------------------------------------------ the silence, read again


def test_a_conversation_that_lands_before_admission_stops_the_due_moment(world: World):
    world.add(TEST_UID, first_days_ago=3)
    world.on_fresh_read = lambda: world.rows[TEST_UID].append(_row(NOW - timedelta(minutes=1), source='phone'))
    assert world.run()['recorded_recently'] == 1
    assert world.sent == [] and world.events == [] and world.today == {}


# ------------------------------------------------------------------ no exposure, no push


@pytest.mark.parametrize('uid', [TEST_UID, CONTROL_UID])
def test_nothing_is_sent_or_owed_when_posthog_does_not_take_the_exposure(world: World, uid: str, caplog):
    world.users.clear()
    world.add(uid)
    world.accept = lambda event: event != push.EXPOSURE_EVENT
    arm_name = push.arm_for(uid)
    before = push.EXPOSURE_NOT_ACCEPTED_TOTAL.labels(arm=arm_name)._value.get()
    due_before = push.DUE_TOTAL.labels(arm=arm_name)._value.get()
    with caplog.at_level(logging.ERROR):
        outcomes = world.run()
    assert outcomes[push.EXPOSURE_NOT_ACCEPTED] == 1 and outcomes[push.SENT] == 0
    assert world.sent == [] and not any(world.dues.values())
    assert world.exposure_counts == {} and world.outcome_index == {} and world.old_claims == {}
    assert push.EXPOSURE_NOT_ACCEPTED_TOTAL.labels(arm=arm_name)._value.get() == before + 1
    assert push.DUE_TOTAL.labels(arm=arm_name)._value.get() == due_before
    assert f'first_week_silence_push exposure_not_accepted uid={uid} day=1 arm={arm_name}' in caplog.text
    # The claims stay spent, the same in both arms.
    assert uid in world.today and world.account_counts[uid] == 1 and world.day_counts == {'2026-12-02': 1}
    # The next exposure PostHog takes is the account's first.
    world.accept = lambda event: True
    world.run(NOW + timedelta(days=1))
    assert [(p['due_index'], p['first_due']) for p in _events(world, push.EXPOSURE_EVENT)] == [(1, True)]


# ------------------------------------------------------------------ outcomes for every exposed account


def test_outcomes_reach_an_account_after_the_pass_stops_reading_it(world: World):
    """First sign-in 27 local days before today: the pass reads the account on days 1 and 2 only."""
    world.add(TEST_UID, first_days_ago=1, signup_days_ago=27)
    days = [world.run(NOW + timedelta(days=n)) for n in (0, 1, 2, 3, 15)]
    assert [day[push.SENT] for day in days] == [1, 1, 0, 0, 0]
    assert [p['day'] for p in _events(world, push.DAY_RECORDED_EVENT)] == [1, 2]
    assert len(_events(world, push.RECORDING_DAYS_EVENT)) == 1
    assert TEST_UID in world.settled and world.outcome_index == {}


def test_outcome_reporting_is_bounded_per_pass(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(push, 'MAX_OUTCOME_ACCOUNTS_PER_PASS', 1)
    world.add(CONTROL_UID)
    world.run()
    world.users.clear()
    first = world.run(NOW + timedelta(days=2, hours=2))
    assert first['outcomes_pending'] == 1 and len(_events(world, push.DAY_RECORDED_EVENT)) == 1
    world.run(NOW + timedelta(days=2, hours=3))
    assert len(_events(world, push.DAY_RECORDED_EVENT)) == 2


# ------------------------------------------------------------------ new claims, on fakeredis


def test_exposures_and_what_outcomes_count_from_are_kept(fake_redis: Any):
    claims = push.claims
    follow = claims.Follow(1764698700, 1764690000, 'America/Los_Angeles')
    assert claims.exposure_count('u1') == 0 and claims.follow('u1') is None
    claims.record_exposure('u1', follow, 2000)
    claims.record_exposure('u1', follow, 3000)  # a later due moment never pushes the earlier outcome back
    assert claims.exposure_count('u1') == 2 and claims.follow('u1') == follow
    assert claims.outcomes_due(1999, 10) == [] and claims.outcomes_due(2000, 10) == ['u1']
    claims.record_exposure('u2', follow, 1000)
    assert claims.outcomes_due(5000, 1) == ['u2']
    claims.schedule_outcomes('u2', 9000)
    assert claims.outcomes_due(5000, 10) == ['u1']
    claims.drop_outcomes('u1')
    assert claims.outcomes_due(10000, 10) == ['u2']
    for key in ('exposures:u1', 'follow:u1'):
        assert 29.9 < fake_redis.ttl(f'first_week_silence_push:{key}') / 86400 <= 30


def test_an_account_can_be_unsettled_for_a_retry(fake_redis: Any):
    claims = push.claims
    assert claims.settle_account('u1')
    claims.unsettle_account('u1')
    assert not claims.account_settled('u1') and claims.settle_account('u1')


def test_the_dry_run_de_dup_is_its_own_short_key(fake_redis: Any):
    claims = push.claims
    assert [claims.dry_run_count_once('u1', '2026-12-02') for _ in range(2)] == [True, False]
    assert claims.dry_run_count_once('u1', '2026-12-03')
    assert 1.9 * 3600 < fake_redis.ttl('first_week_silence_push:dry_run:u1:2026-12-02') <= 2 * 3600
    assert sorted(fake_redis.keys()) == [
        'first_week_silence_push:dry_run:u1:2026-12-02',
        'first_week_silence_push:dry_run:u1:2026-12-03',
    ]


def test_a_daily_push_starts_the_24h_push_gap(fake_redis: Any):
    silent = push.silent_claims
    assert silent.claim_account('u1', 3600)
    silent.hold_account('u1', 7 * 86400)
    assert silent.account_claimed('u1') and not silent.claim_account('u1', 3600)
    assert 6.9 < fake_redis.ttl('users:u1:silent_device_push') / 86400 <= 7
    silent.hold_account('u2', 7 * 86400)
    assert silent.account_claimed('u2')


# ------------------------------------------------------------------ the rule's payload

_BUILT_IN_FINGERPRINT = push.push_config.fingerprint_of(push.FLAG_KEY, push.BUILT_IN)


def test_with_no_payload_the_pass_says_it_ran_on_the_built_in_values(world: World, caplog):
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    assert (
        f'first_week_silence_push config source=built_in fingerprint={_BUILT_IN_FINGERPRINT} daily_cap=2000 languages=0'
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
    assert f'first_week_silence_push config source=payload fingerprint={_BUILT_IN_FINGERPRINT} ' in caplog.text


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
    assert 'first_week_silence_push payload_refused field=payload' in caplog.text
    assert f'first_week_silence_push config source=built_in fingerprint={_BUILT_IN_FINGERPRINT} ' in caplog.text
    assert [(f['component'], f['from_mode'], f['to_mode'], f['outcome']) for f in fallbacks] == [
        ('feature_flags', 'first_week_silence_push_payload', 'first_week_silence_push_built_in', 'degraded')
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
