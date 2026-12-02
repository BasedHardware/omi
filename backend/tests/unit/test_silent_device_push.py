"""The 48 h silent-device push: who gets it, when, how often, and where its tap lands."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
import pytz

import utils.other.silent_device_push as push
from utils.notification_dispatch import NotificationDispatchOutcome, NotificationDispatchStatus, NotificationKind

ROOT_DIR = Path(__file__).resolve().parents[3]

# 10:30 in Los Angeles (PST, UTC-8): inside the send hour.
NOW = datetime(2026, 12, 2, 18, 30, tzinfo=timezone.utc)
UID = 'uid-1'


def _user(**overrides: Any) -> Dict[str, Any]:
    subscription = {
        'plan': 'unlimited_v2',
        'status': 'active',
        'current_period_end': int((NOW + timedelta(days=20)).timestamp()),
        'cancel_at_period_end': False,
        'stripe_subscription_id': 'sub_1',
    }
    subscription.update(overrides.pop('subscription', {}))
    user: Dict[str, Any] = {'subscription': subscription, 'time_zone': 'America/Los_Angeles', 'fcm_token': 'legacy'}
    user.update(overrides)
    return user


class World:
    """The reads and writes the pass makes, with a clock, so several days can be played."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = NOW
        self.users: Dict[str, Dict[str, Any]] = {UID: _user()}
        self.newest: Dict[str, Optional[datetime]] = {UID: NOW - timedelta(hours=50)}
        self.paired = {UID}
        self.tokens: Dict[str, List[str]] = {UID: ['token-1']}
        self.deleting: set[str] = set()
        self.claims: Dict[str, datetime] = {}
        self.sent: List[Any] = []
        self.delivered = 1
        self.reads: List[str] = []

        async def run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
            return fn(*args)

        def paid_plan_users() -> list:
            self.reads.append('users')
            return list(self.users.items())

        def newest_at(uid: str) -> Optional[datetime]:
            self.reads.append(f'newest:{uid}')
            return self.newest.get(uid)

        def claimed(uid: str) -> bool:
            return uid in self.claims and self.claims[uid] > self.now

        def claim(uid: str, gap_seconds: int) -> bool:
            if claimed(uid):
                return False
            self.claims[uid] = self.now + timedelta(seconds=gap_seconds)
            return True

        def dispatch(intent: Any) -> NotificationDispatchOutcome:
            self.sent.append(intent)
            return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=self.delivered)

        monkeypatch.setattr(push, 'run_blocking', run_blocking)
        monkeypatch.setattr(push.notification_db, 'get_paid_plan_users', paid_plan_users)
        monkeypatch.setattr(push.notification_db, 'get_newest_conversation_at', newest_at)
        monkeypatch.setattr(push.notification_db, 'has_omi_device_conversation', lambda uid: uid in self.paired)
        monkeypatch.setattr(push.notification_db, 'get_all_tokens', lambda uid, **_k: list(self.tokens.get(uid, [])))
        monkeypatch.setattr(push, 'account_deletion_blocks_user_work', lambda uid: uid in self.deleting)
        monkeypatch.setattr(push.redis_db, 'silent_device_push_claimed', claimed)
        monkeypatch.setattr(push.redis_db, 'claim_silent_device_push', claim)
        monkeypatch.setattr(push, 'dispatch_notification', dispatch)
        monkeypatch.setenv(push.MODE_ENV, 'on')

    def run(self, at: Optional[datetime] = None) -> Any:
        if at is not None:
            self.now = at
        return asyncio.run(push.run_silent_device_push(self.now))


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
    assert world.reads == [] and world.sent == [] and world.claims == {}


def test_dry_run_logs_who_would_get_it_and_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.WOULD_SEND] == 1
    assert world.sent == [] and world.claims == {}
    assert f'silent_device_push dry_run would_send uid={UID} silent_hours=50' in caplog.text


def test_dry_run_leaves_out_an_account_that_already_got_it(world: World, monkeypatch: pytest.MonkeyPatch):
    world.run()
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    assert world.run()['already_sent'] == 1
    assert len(world.sent) == 1


# ------------------------------------------------------------------ the push itself


def test_on_sends_one_push_that_opens_the_device_page(world: World):
    outcomes = world.run()
    assert outcomes[push.SENT] == 1
    (intent,) = world.sent
    assert intent.user_id == UID
    assert intent.title == "Omi hasn't heard anything for 2 days"
    assert intent.body == 'Tap to check it.'
    assert intent.kind is NotificationKind.SILENT_DEVICE
    assert dict(intent.data) == {'type': 'silent_device', 'navigate_to': '/settings/device'}


def test_copy_counts_the_days_and_has_no_long_dashes(world: World):
    world.newest[UID] = NOW - timedelta(days=5, hours=3)
    world.run()
    assert world.sent[0].title == "Omi hasn't heard anything for 5 days"
    for text in (world.sent[0].title, push.PUSH_BODY):
        assert '—' not in text and '–' not in text


def test_tap_target_is_the_page_the_home_quiet_row_opens():
    """The row's Check, and the route this push carries, both open DeviceSettings."""
    route = push.PUSH_DATA['navigate_to']
    assert route == '/settings/device'
    # The app routes a push with an unknown `push_type` nowhere; this one must rely on navigate_to.
    assert 'push_type' not in push.PUSH_DATA

    app = ROOT_DIR / 'app' / 'lib'
    quiet_row = (app / 'pages' / 'home' / 'widgets' / 'quiet_payer_row.dart').read_text()
    assert 'routeToPage(context, widget.devicePage?.call() ?? const DeviceSettings())' in quiet_row

    deep_links = (app / 'pages' / 'home' / 'home_deep_links.dart').read_text()
    alias, page_id = route.strip('/').split('/')
    settings_case = re.search(rf"case '{alias}':(.*?)\n    case ", deep_links, re.DOTALL)
    assert settings_case, 'the settings deep link is gone'
    assert f"if (id == '{page_id}') unawaited(routeToPage(context, const DeviceSettings()));" in settings_case.group(1)

    notifications = (app / 'services' / 'notifications.dart').read_text()
    assert "final navigateTo = data['navigate_to'];" in notifications


# ------------------------------------------------------------------ who is left out


@pytest.mark.parametrize(
    'user, reason',
    [
        ({}, 'free_plan'),
        (_user(subscription={'plan': 'basic'}), 'free_plan'),
        # A past_due or fully cancelled subscription is stored as Basic by the Stripe webhook.
        (_user(subscription={'plan': 'basic', 'stripe_subscription_id': 'sub_past_due'}), 'free_plan'),
        (_user(subscription={'plan': 'free'}), 'free_plan'),
        (_user(subscription={'status': 'inactive'}), 'inactive'),
        (_user(subscription={'current_period_end': int((NOW - timedelta(seconds=1)).timestamp())}), 'period_closed'),
        (_user(subscription={'current_period_end': None}), 'period_closed'),
        (_user(subscription={'cancel_at_period_end': True}), 'cancelled'),
        (_user(subscription={'cancel_at_period_end': True, 'prepaid': True}), 'cancelled'),
        (_user(notifications_enabled=False), 'notifications_off'),
        (_user(time_zone=None), 'time_zone_unknown'),
        (_user(time_zone='Mars/Olympus'), 'time_zone_unknown'),
        (_user(time_zone='Europe/London'), 'not_send_hour'),
    ],
)
def test_excluded_accounts_get_nothing_and_cost_no_conversation_read(world: World, user: dict, reason: str):
    world.users[UID] = user
    outcomes = world.run()
    assert outcomes[reason] == 1
    assert world.reads == ['users'] and world.sent == [] and world.claims == {}


@pytest.mark.parametrize('plan', ['unlimited', 'architect', 'operator', 'plus', 'unlimited_v2'])
def test_every_paid_plan_and_a_trial_qualify(plan: str):
    # A trial is stored exactly like a paying subscription: paid plan, active, open period.
    assert push.account_refusal(_user(subscription={'plan': plan}), NOW) is None


def test_an_account_that_never_recorded_with_an_omi_gets_nothing(world: World):
    world.paired.clear()
    assert world.run()['never_paired'] == 1
    assert world.sent == [] and world.claims == {}


def test_an_account_with_no_conversation_gets_nothing(world: World):
    world.newest[UID] = None
    assert world.run()['no_conversation'] == 1
    assert world.sent == []


def test_an_account_being_deleted_gets_nothing(world: World):
    world.deleting.add(UID)
    assert world.run()['account_deletion'] == 1
    assert world.sent == [] and world.claims == {}


def test_no_push_token_spends_no_claim(world: World):
    world.tokens[UID] = []
    world.users[UID] = _user(fcm_token=None)
    assert world.run()['no_push_token'] == 1
    assert world.sent == [] and world.claims == {}


# ------------------------------------------------------------------ the 48 hour boundary


@pytest.mark.parametrize(
    'silent_for, reason',
    [
        (timedelta(hours=48) - timedelta(seconds=1), 'recorded_recently'),
        (timedelta(hours=48), None),
        (timedelta(days=7) - timedelta(seconds=1), None),
        (timedelta(days=7), 'silent_too_long'),
        (timedelta(days=120), 'silent_too_long'),
    ],
)
def test_silence_window_is_48_hours_to_7_days(world: World, silent_for: timedelta, reason: Optional[str]):
    assert push.silence_refusal(NOW - silent_for, NOW) == reason
    world.newest[UID] = NOW - silent_for
    outcomes = world.run()
    assert len(world.sent) == (1 if reason is None else 0)
    assert outcomes[reason or push.SENT] == 1


# ------------------------------------------------------------------ once per spell, once per 7 days


def test_one_push_per_silent_spell_however_long_it_lasts(world: World):
    """Every 15-minute tick for 30 days of one unbroken spell sends exactly one push."""
    spell_started = world.newest[UID]
    tick = NOW.replace(minute=0)
    sent_at: List[datetime] = []
    for _ in range(30 * 24 * 4):
        before = len(world.sent)
        world.run(tick)
        if len(world.sent) > before:
            sent_at.append(tick)
        tick += timedelta(minutes=15)
    assert sent_at == [NOW.replace(minute=0)]
    # The claim ran out on day 7, and the spell was already past its window by then.
    assert world.claims[UID] < tick
    assert push.silence_refusal(spell_started, world.claims[UID]) == 'silent_too_long'
    assert push.SILENT_UNTIL <= push.SILENT_AFTER + push.MIN_GAP


def test_a_second_spell_inside_7_days_gets_nothing_and_after_7_days_gets_one(world: World):
    first = NOW.replace(minute=0)
    world.run(first)
    assert len(world.sent) == 1

    # Records again a day later, then goes quiet: a new spell that is 48 h old on day 3.
    world.newest[UID] = first + timedelta(days=1)
    for day in range(3, 7):
        assert world.run(first + timedelta(days=day))['already_sent'] == 1
    assert len(world.sent) == 1

    # Day 7: the claim is gone and the second spell is 6 days old, still inside its window.
    assert world.run(first + timedelta(days=7))[push.SENT] == 1
    assert len(world.sent) == 2
    assert world.sent[1].title == "Omi hasn't heard anything for 6 days"


def test_the_claim_is_taken_before_the_send_and_kept_when_delivery_fails(world: World):
    world.delivered = 0
    assert world.run()['not_delivered'] == 1
    assert UID in world.claims
    world.delivered = 1
    assert world.run(NOW + timedelta(minutes=15))['already_sent'] == 1
    assert len(world.sent) == 1


def test_a_redis_failure_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    def broken(_uid: str, _gap: int) -> bool:
        raise ConnectionError('redis down')

    monkeypatch.setattr(push.redis_db, 'claim_silent_device_push', broken)
    assert world.run()['error'] == 1
    assert world.sent == []


# ------------------------------------------------------------------ local time


def test_it_only_ever_goes_out_in_the_10_oclock_hour_never_in_quiet_hours():
    """Every common time zone, every 15-minute tick of two days (one across a DST change)."""
    zones = [pytz.timezone(name) for name in pytz.common_timezones]
    for day in (datetime(2026, 12, 2, tzinfo=timezone.utc), datetime(2026, 3, 8, tzinfo=timezone.utc)):
        for quarter in range(96):
            tick = day + timedelta(minutes=15 * quarter)
            for zone in zones:
                user = _user(time_zone=zone.zone, subscription={'current_period_end': int(tick.timestamp()) + 86400})
                local_hour = tick.astimezone(zone).hour
                allowed = push.account_refusal(user, tick) is None
                assert allowed == (local_hour == push.SEND_LOCAL_HOUR), (zone.zone, tick)
                if allowed:
                    assert push.QUIET_HOURS_END <= local_hour < push.QUIET_HOURS_START


@pytest.mark.parametrize(
    'time_zone, utc_send_hour_start',
    [
        ('America/Los_Angeles', datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)),
        ('Asia/Kolkata', datetime(2026, 12, 2, 4, 30, tzinfo=timezone.utc)),
        ('Asia/Kathmandu', datetime(2026, 12, 2, 4, 15, tzinfo=timezone.utc)),
        ('Australia/Sydney', datetime(2026, 12, 1, 23, 0, tzinfo=timezone.utc)),
        ('Pacific/Kiritimati', datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc)),
    ],
)
def test_each_account_gets_it_at_its_own_10_oclock(world: World, time_zone: str, utc_send_hour_start: datetime):
    world.users[UID] = _user(time_zone=time_zone)
    world.newest[UID] = utc_send_hour_start - timedelta(hours=60)
    assert world.run(utc_send_hour_start - timedelta(minutes=15))['not_send_hour'] == 1
    assert world.sent == []
    assert world.run(utc_send_hour_start)[push.SENT] == 1
    assert world.run(utc_send_hour_start + timedelta(hours=1))['not_send_hour'] == 1
    assert len(world.sent) == 1


# ------------------------------------------------------------------ the pass


def test_one_failing_account_does_not_stop_the_others(world: World, monkeypatch: pytest.MonkeyPatch):
    world.users['uid-2'] = _user()
    world.newest['uid-2'] = NOW - timedelta(hours=60)
    world.paired.add('uid-2')
    world.tokens['uid-2'] = ['token-2']
    real = push.notification_db.get_newest_conversation_at

    def flaky(uid: str) -> Optional[datetime]:
        if uid == UID:
            raise TimeoutError('firestore')
        return real(uid)

    monkeypatch.setattr(push.notification_db, 'get_newest_conversation_at', flaky)
    outcomes = world.run()
    assert outcomes['error'] == 1 and outcomes[push.SENT] == 1
    assert [intent.user_id for intent in world.sent] == ['uid-2']


def test_the_pass_stops_at_its_time_budget_and_leaves_the_rest_for_the_next_tick(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    for index in range(2, 20):
        world.users[f'uid-{index}'] = _user()
    monkeypatch.setattr(push, 'PASS_BUDGET_SECONDS', 0.0)
    outcomes = world.run()
    assert outcomes['deferred_budget'] == 19
    assert world.sent == []


def test_a_tick_that_runs_out_of_budget_does_not_starve_the_same_accounts(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    """Four ticks that each reach only one batch still reach different accounts."""
    for index in range(2, 33):
        uid = f'uid-{index}'
        world.users[uid] = _user()
        world.newest[uid] = NOW - timedelta(hours=60)
        world.paired.add(uid)
        world.tokens[uid] = [f'token-{index}']
    clock = iter(range(1000))
    monkeypatch.setattr(push, 'monotonic', lambda: float(next(clock)))
    monkeypatch.setattr(push, 'PASS_BUDGET_SECONDS', 1.5)
    for quarter in range(4):
        world.run(NOW.replace(minute=15 * quarter))
    assert len({intent.user_id for intent in world.sent}) == 32


# ------------------------------------------------------------------ the claim and the reads


class _FakeRedis:
    def __init__(self) -> None:
        self.calls: List[Any] = []
        self.keys: Dict[str, int] = {}

    def set(self, key: str, value: str, nx: bool = False, ex: Optional[int] = None) -> Optional[bool]:
        self.calls.append(('set', key, value, nx, ex))
        if nx and key in self.keys:
            return None
        self.keys[key] = ex or 0
        return True

    def exists(self, key: str) -> int:
        return int(key in self.keys)


def test_the_claim_is_one_atomic_set_that_lasts_the_gap(monkeypatch: pytest.MonkeyPatch):
    import database.redis_db as redis_db

    fake = _FakeRedis()
    monkeypatch.setattr(redis_db, 'r', fake)
    assert redis_db.silent_device_push_claimed(UID) is False
    assert redis_db.claim_silent_device_push(UID, 604800) is True
    assert redis_db.claim_silent_device_push(UID, 604800) is False
    assert redis_db.silent_device_push_claimed(UID) is True
    assert fake.calls[0] == ('set', f'users:{UID}:silent_device_push', '1', True, 604800)
    assert int(push.MIN_GAP.total_seconds()) == 604800


class _Query:
    def __init__(self, client: '_Firestore', path: str) -> None:
        self.client, self.path, self.ops = client, path, []

    def __getattr__(self, name: str):
        def step(*args: Any, **kwargs: Any):
            if name == 'stream':
                self.client.queries.append((self.path, self.ops))
                return iter(self.client.results.pop(0))
            if name in ('document', 'collection'):
                self.path += f'/{args[0]}'
            else:
                self.ops.append((name, args, kwargs))
            return self

        return step


class _Doc:
    def __init__(self, doc_id: str, data: Dict[str, Any]) -> None:
        self.id, self._data = doc_id, data

    def to_dict(self) -> Dict[str, Any]:
        return self._data


class _Firestore:
    def __init__(self, *results: list) -> None:
        self.results, self.queries = list(results), []

    def collection(self, name: str) -> _Query:
        return _Query(self, name)


def test_the_reads_ask_for_paid_plans_the_newest_conversation_and_an_omi_source():
    import database.notifications as db

    created = datetime(2026, 11, 30, tzinfo=timezone.utc)
    client = _Firestore(
        [_Doc('a', {'subscription': {'plan': 'plus'}})], [_Doc('c1', {'created_at': created})], [], [_Doc('c2', {})], []
    )
    assert db.get_paid_plan_users(firestore_client=client) == [('a', {'subscription': {'plan': 'plus'}})]
    assert db.get_newest_conversation_at('a', firestore_client=client) == created
    assert db.get_newest_conversation_at('a', firestore_client=client) is None
    assert db.has_omi_device_conversation('a', firestore_client=client) is True
    assert db.has_omi_device_conversation('a', firestore_client=client) is False

    paid, newest, _, paired, _ = client.queries
    assert paid[0] == 'users'
    plan_filter = paid[1][0][2]['filter']
    assert (plan_filter.field_path, plan_filter.op_string) == ('subscription.plan', 'in')
    assert plan_filter.value == ['architect', 'operator', 'plus', 'unlimited', 'unlimited_v2']
    assert 'basic' not in plan_filter.value
    assert newest[0] == 'users/a/conversations'
    assert [op[0] for op in newest[1]] == ['order_by', 'limit', 'select']
    assert newest[1][0][1] == ('created_at',) and newest[1][0][2] == {'direction': 'DESCENDING'}
    source_filter = paired[1][0][2]['filter']
    assert (source_filter.field_path, source_filter.op_string, source_filter.value) == (
        'source',
        'in',
        ['omi', 'friend'],
    )
