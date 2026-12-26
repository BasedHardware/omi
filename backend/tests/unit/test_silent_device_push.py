"""The 24 h silent-device push: who gets it, when, how often, and where its tap lands."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest
import pytz

import utils.other.silent_device_push as push
import utils.other.wear_sequence_config as config
from database.notifications import NewestConversation
from tests.unit.fixtures.deletion_marks import DeletionMarks
from utils.executors import run_blocking as real_run_blocking
from utils.notification_dispatch import NotificationDispatchOutcome, NotificationDispatchStatus, NotificationKind
from utils.omi_flags import FlagRule, Snapshot

ROOT_DIR = Path(__file__).resolve().parents[3]

# 10:30 in Los Angeles (PST, UTC-8): inside the send hour.
NOW = datetime(2026, 12, 2, 18, 30, tzinfo=timezone.utc)
UID = 'uid-1'
# An Omi pendant's recording, relayed by the iPhone app.
FROM_OMI = ('omi', 'ios')


def _last(ended_at: datetime, source: Optional[str] = 'omi', platform: Optional[str] = 'ios') -> NewestConversation:
    return NewestConversation(ended_at, source, platform, ('rec-1',) if platform is None else ())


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
        self.marks = DeletionMarks(monkeypatch)
        self.users: Dict[str, Dict[str, Any]] = {UID: _user()}
        self.newest: Dict[str, Optional[datetime]] = {UID: NOW - timedelta(hours=50)}
        # (source, client_platform) of each account's newest conversation.
        self.last_from: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
        # What the account's document says when it is read again just before the push.
        self.fresh: Dict[str, Optional[Dict[str, Any]]] = {}
        self.on_newest_read: Optional[Callable[[], None]] = None
        # Accounts whose server-cut newest conversation came from a recording the phone app relayed.
        self.paired: set[str] = set()
        self.on_fresh_read: Optional[Callable[[], None]] = None
        self.on_claim: Optional[Callable[[], None]] = None
        # The dispatcher's own reads (deletion marker, tokens), made before it asks the sender again.
        self.on_dispatch_read: Optional[Callable[[], None]] = None
        # The recordings each account's server-cut newest conversation names, when not the default one.
        self.recordings: Dict[str, Tuple[str, ...]] = {}
        self.unproven: set[str] = set()
        self.tokens: Dict[str, List[str]] = {UID: ['token-1']}
        self.deleting: set[str] = set()
        self.claims: Dict[str, datetime] = {}
        self.day_counts: Dict[str, int] = {}
        self.sent: List[Any] = []
        self.delivered = 1
        self.reads: List[str] = []
        # The Omi rules as the flag store serves them; none written unless a test writes one.
        self.rules: Dict[str, FlagRule] = {}
        monkeypatch.setattr(push.push_rule.omi_flags, 'snapshot', lambda: Snapshot(rules=dict(self.rules)))

        async def run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
            return fn(*args)

        def paid_plan_users(limit: int) -> list:
            self.reads.append('users')
            return list(self.users.items())[:limit]

        def newest(uid: str) -> Optional[NewestConversation]:
            self.reads.append(f'newest:{uid}')
            if self.on_newest_read is not None:
                self.on_newest_read()
            created_at = self.newest.get(uid)
            if created_at is None:
                return None
            last = _last(created_at, *self.last_from.get(uid, FROM_OMI))
            return last._replace(recording_ids=self.recordings[uid]) if uid in self.recordings else last

        def fresh_user(uid: str) -> Optional[Dict[str, Any]]:
            self.reads.append(f'fresh:{uid}')
            if self.on_fresh_read is not None:
                self.on_fresh_read()
            return self.fresh[uid] if uid in self.fresh else self.users.get(uid)

        def claimed(uid: str) -> bool:
            return uid in self.claims and self.claims[uid] > self.now

        def claim(uid: str, gap_seconds: int) -> bool:
            if claimed(uid):
                return False
            self.claims[uid] = self.now + timedelta(seconds=gap_seconds)
            if self.on_claim is not None:
                self.on_claim()
            return True

        def reserve_daily_slot(day: str, cap: int) -> bool:
            self.day_counts[day] = self.day_counts.get(day, 0) + 1
            return self.day_counts[day] <= cap

        def dispatch(intent: Any) -> NotificationDispatchOutcome:
            # As the real transport does: its reads first, then the sender's last word, then FCM.
            if self.on_dispatch_read is not None:
                self.on_dispatch_read()
            if intent.before_send is not None and not intent.before_send():
                return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=0)
            self.sent.append(intent)
            return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=self.delivered)

        monkeypatch.setattr(push, 'run_blocking', run_blocking)
        monkeypatch.setattr(push.notification_db, 'get_paid_plan_users', paid_plan_users)
        monkeypatch.setattr(push.notification_db, 'get_newest_conversation', newest)
        monkeypatch.setattr(push.notification_db, 'get_silent_device_user', fresh_user)

        def paired(uid: str, recording_id: Optional[str]) -> bool:
            self.reads.append(f'paired:{uid}:{recording_id}')
            return uid in self.paired and recording_id not in self.unproven

        monkeypatch.setattr(push.notification_db, 'recording_relayed_by_phone_app', paired)
        monkeypatch.setattr(push.notification_db, 'get_all_tokens', lambda uid, **_k: list(self.tokens.get(uid, [])))
        monkeypatch.setattr(push, 'account_deletion_blocks_user_work', lambda uid: uid in self.deleting)
        monkeypatch.setattr(push.claims, 'account_claimed', claimed)
        monkeypatch.setattr(push.claims, 'claim_account', claim)
        monkeypatch.setattr(push.claims, 'reserve_daily_slot', reserve_daily_slot)
        monkeypatch.setattr(push.claims, 'daily_count', lambda day: self.day_counts.get(day, 0))
        monkeypatch.setattr(push, 'dispatch_notification', dispatch)
        monkeypatch.setenv(push.MODE_ENV, 'on')

    def add_silent_owner(self, uid: str, silent_for: timedelta = timedelta(hours=30)) -> None:
        self.users[uid] = _user()
        self.newest[uid] = self.now - silent_for
        self.tokens[uid] = [f'token-{uid}']

    def run(self, at: Optional[datetime] = None) -> Any:
        if at is not None:
            self.now = at
        return asyncio.run(push.run_silent_device_push(self.now))

    def rule(self, active: bool = True, variant: Optional[str] = None, **payload: Any) -> None:
        """Write this push's rule, its payload carrying the given fields."""
        key = push.RULE_KEY
        self.rules[key] = FlagRule(
            key,
            active=active,
            rollout_percentage=100.0,
            variant=variant,
            payload=json.dumps(payload) if payload else None,
        )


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
    assert world.reads == [] and world.sent == [] and world.claims == {} and world.day_counts == {}


def test_dry_run_logs_who_would_get_it_and_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.WOULD_SEND] == 1
    assert world.sent == [] and world.claims == {} and world.day_counts == {}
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
    world.newest[UID] = NOW - timedelta(hours=30)
    world.run()
    assert world.sent[0].title == "Omi hasn't heard anything for a day"
    assert push.push_title(timedelta(days=2, hours=3)) == "Omi hasn't heard anything for 2 days"
    for text in (world.sent[0].title, push.push_title(timedelta(days=2)), push.PUSH_BODY):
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
    settings_body = settings_case.group(1)
    assert re.search(
        rf"'{re.escape(page_id)}'\s*=>\s*const\s+DeviceSettings\(\)",
        settings_body,
    ), f"the settings deep link no longer maps '{page_id}' to DeviceSettings"
    assert re.search(
        r"\.push\(omiPageRoute(?:<[^>]+>)?\(builder:\s*\(_\)\s*=>\s*page\)\)",
        settings_body,
    ), 'the settings deep link no longer pushes the mapped page'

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


@pytest.mark.parametrize(
    'last_from, reason',
    [
        (('phone', 'ios'), 'last_recording_not_omi'),
        (('desktop', None), 'last_recording_not_omi'),
        (('sdcard', 'ios'), 'last_recording_not_omi'),
        (('onboarding', 'ios'), 'last_recording_not_omi'),
        ((None, 'ios'), 'last_recording_not_omi'),
        # A client that names no source is tagged ``omi`` by default: no proof of a pendant.
        (('omi', None), 'no_pendant_proof'),
        (('omi', 'macos'), 'no_pendant_proof'),
        (('friend', 'android'), None),
        (('omi', 'android'), None),
    ],
)
def test_only_an_omi_recording_counts_and_the_phone_app_must_have_relayed_one(
    world: World, last_from: Tuple[Optional[str], Optional[str]], reason: Optional[str]
):
    """The last thing the account recorded decides: a pendant recording behind a newer phone one earns nothing."""
    world.last_from[UID] = last_from
    assert world.run()[reason or push.SENT] == 1
    assert len(world.sent) == (1 if reason is None else 0)
    if reason is not None:
        assert world.claims == {} and world.day_counts == {}
    # The phone app's own word on the newest conversation needs no second read; neither does a
    # conversation that names no recording to ask about.
    assert any(read.startswith(f'paired:{UID}') for read in world.reads) == (last_from == ('omi', None))


def test_a_conversation_cut_from_uploaded_audio_counts_when_the_phone_app_relayed_its_recording(world: World):
    """It carries the pendant's source and no platform: the recording it was cut from is the proof."""
    world.last_from[UID] = ('omi', None)
    world.paired.add(UID)
    assert world.run()[push.SENT] == 1
    assert f'paired:{UID}:rec-1' in world.reads


def test_a_card_cut_from_several_recordings_needs_every_one_of_them_proven(world: World):
    """The pieces are not stored in time order, so no single one stands for the last capture: a card
    that also holds phone-microphone speech earns nothing."""
    world.last_from[UID] = ('omi', None)
    world.paired.add(UID)
    world.recordings[UID] = ('rec-phone', 'rec-pendant')
    world.unproven.add('rec-phone')
    assert world.run()['no_pendant_proof'] == 1
    assert world.sent == [] and world.claims == {} and world.day_counts == {}

    world.unproven.clear()
    assert world.run()[push.SENT] == 1
    assert {f'paired:{UID}:rec-phone', f'paired:{UID}:rec-pendant'} <= set(world.reads)


def test_a_card_cut_from_too_many_recordings_is_not_proven():
    import database.notifications as db

    created = datetime(2026, 11, 30, tzinfo=timezone.utc)
    pieces = [{'recording_id': f'rec-{index}'} for index in range(db.MAX_PROVEN_RECORDINGS + 1)]
    client = _Firestore([_Doc('c', {'created_at': created, 'source': 'omi', 'recording_pieces': pieces})])
    assert db.get_newest_conversation('a', firestore_client=client) == NewestConversation(created, 'omi', None, ())


def test_a_card_that_names_no_recording_is_not_proven(world: World):
    world.last_from[UID] = ('omi', None)
    world.paired.add(UID)
    world.recordings[UID] = ()
    assert world.run()['no_pendant_proof'] == 1 and world.sent == []


# ------------------------------------------------------------------ the dispatcher's own reads


def test_a_dispatcher_read_that_crosses_utc_midnight_hands_nothing_to_fcm(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    """The 300th push of the old day must not leave on the new one: the slot and the claim stay spent."""
    start = datetime(2026, 12, 2, 23, 59, 30, tzinfo=timezone.utc)
    world.users[UID] = _user(time_zone='Australia/Adelaide')
    world.newest[UID] = start - timedelta(hours=30)
    world.day_counts['2026-12-02'] = push.MAX_SENDS_PER_DAY - 1
    _slow_read(world, monkeypatch, 40.0, 'dispatch')
    assert world.run(start)[push.PAST_CUTOFF] == 1
    assert world.sent == []
    assert world.day_counts == {'2026-12-02': push.MAX_SENDS_PER_DAY} and UID in world.claims


@pytest.mark.parametrize('time_zone, start', [
    ('America/Los_Angeles', NOW.replace(minute=59, second=30)),
    ('Asia/Kathmandu', datetime(2026, 12, 2, 5, 14, 30, tzinfo=timezone.utc)),
])  # fmt: skip
def test_a_dispatcher_read_that_outlasts_the_10_oclock_hour_hands_nothing_to_fcm(
    world: World, monkeypatch: pytest.MonkeyPatch, time_zone: str, start: datetime
):
    world.users[UID] = _user(time_zone=time_zone)
    world.newest[UID] = start - timedelta(hours=30)
    _slow_read(world, monkeypatch, 40.0, 'dispatch')
    assert world.run(start)[push.PAST_CUTOFF] == 1 and world.sent == []


def test_a_dispatcher_read_that_outlasts_the_pass_hands_nothing_to_fcm(world: World, monkeypatch: pytest.MonkeyPatch):
    """A worker stuck in the token read until after the pass was given up must not send when it wakes."""
    _slow_read(world, monkeypatch, push.PASS_TIMEOUT_SECONDS + 1.0, 'dispatch')
    assert world.run()[push.PAST_CUTOFF] == 1 and world.sent == []


def test_the_real_transport_asks_the_sender_after_its_token_read_and_before_fcm(monkeypatch: pytest.MonkeyPatch):
    """Below the dispatcher seam: the real dispatcher and the real per-user send, with only the
    deletion marker, the token read and FCM itself replaced."""
    import utils.notification_dispatch as dispatch_module
    import utils.notifications as transport

    events: List[str] = []
    monkeypatch.setattr(transport, 'account_deletion_blocks_user_work', lambda uid: events.append('deletion') and False)
    monkeypatch.setattr(transport.notification_db, 'get_all_tokens', lambda uid: events.append('tokens') or ['t-1'])
    monkeypatch.setattr(transport, '_send_messages', lambda messages: events.append('fcm') or [])
    monkeypatch.setattr(transport, '_collect_send_results', lambda response, tokens: (len(tokens), []))
    dispatcher = dispatch_module.NotificationDispatcher(deletion_blocks=lambda uid: False)

    def intent(answer: bool) -> dispatch_module.NotificationIntent:
        return dispatch_module.NotificationIntent(
            user_id=UID,
            title='t',
            body='b',
            source='silent_device_push',
            kind=NotificationKind.SILENT_DEVICE,
            before_send=lambda: events.append('asked') or answer,
        )

    assert dispatcher.dispatch(intent(False)).delivered == 0
    assert events == ['deletion', 'tokens', 'asked']
    events.clear()
    assert dispatcher.dispatch(intent(True)).delivered == 1
    assert events == ['deletion', 'tokens', 'asked', 'fcm']
    with pytest.raises(ValueError):
        asyncio.run(dispatcher.dispatch_async(intent(True)))


@pytest.mark.parametrize('end_field', ['finished_at', 'recorded_end'])
def test_the_silence_is_counted_from_the_end_of_the_last_recording(end_field: str):
    """Opened 25 hours ago, ended five minutes ago: the Omi was heard five minutes ago."""
    import database.notifications as db

    row = {'created_at': NOW - timedelta(hours=25), 'source': 'omi', 'client_platform': 'ios'}
    row[end_field] = NOW - timedelta(minutes=5)
    newest = db.get_newest_conversation('a', firestore_client=_Firestore([_Doc('c1', row)]))
    assert newest is not None and newest.last_activity_at == NOW - timedelta(minutes=5)
    assert push.silence_refusal(newest, NOW) == 'recorded_recently'


def test_a_recording_that_ended_while_the_pass_was_reading_is_seen_before_the_push(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    """24 h to the second at the start of the pass is judged again on the later clock, and still holds."""
    world.newest[UID] = NOW - timedelta(hours=72) + timedelta(seconds=20)
    _slow_read(world, monkeypatch, 40.0, 'fresh')
    assert world.run()['silent_too_long'] == 1
    assert world.sent == [] and world.claims == {} and world.day_counts == {}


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


# ------------------------------------------------------------------ the 24 hour boundary


@pytest.mark.parametrize(
    'silent_for, reason',
    [
        (timedelta(hours=24) - timedelta(seconds=1), 'recorded_recently'),
        (timedelta(hours=24), None),
        (timedelta(hours=72) - timedelta(seconds=1), None),
        (timedelta(hours=72), 'silent_too_long'),
        (timedelta(days=7), 'silent_too_long'),
        (timedelta(days=120), 'silent_too_long'),
    ],
)
def test_silence_window_is_24_to_72_hours(world: World, silent_for: timedelta, reason: Optional[str]):
    assert push.silence_refusal(_last(NOW - silent_for), NOW) == reason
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
    # The claim ran out on day 7, and the spell was past its 72-hour window long before.
    assert world.claims[UID] < tick
    assert spell_started is not None
    assert push.silence_refusal(_last(spell_started), world.claims[UID]) == 'silent_too_long'
    assert push.SILENT_UNTIL <= push.SILENT_AFTER + push.MIN_GAP


def test_a_second_spell_inside_7_days_gets_nothing_and_a_later_one_gets_one(world: World):
    first = NOW.replace(minute=0)
    world.run(first)
    assert len(world.sent) == 1

    # Records again a day later, then goes quiet: a new spell that is 24 h old on day 2.
    world.newest[UID] = first + timedelta(days=1)
    for day in (2, 3):
        assert world.run(first + timedelta(days=day))['already_sent'] == 1
    # Day 4 on: that spell is past its window, and the claim running out on day 7 changes nothing.
    for day in range(4, 10):
        assert world.run(first + timedelta(days=day))['silent_too_long'] == 1
    assert len(world.sent) == 1

    # Records again on day 9, goes quiet: the third spell is a minute short of 24 h on day 10
    # and the claim is gone.
    world.newest[UID] = first + timedelta(days=9, minutes=1)
    assert world.run(first + timedelta(days=10))['recorded_recently'] == 1
    assert world.run(first + timedelta(days=11))[push.SENT] == 1
    assert len(world.sent) == 2
    assert world.sent[1].title == "Omi hasn't heard anything for a day"


# ------------------------------------------------------------------ the backlog and the daily cap


def test_the_first_day_on_leaves_the_backlog_of_long_silent_owners_alone(world: World):
    """Owners silent for 4 days to a year get nothing on any tick of the first week."""
    for index, days in enumerate((4, 5, 6, 7, 13, 30, 90, 365)):
        world.add_silent_owner(f'old-{index}', timedelta(days=days, hours=1))
    world.add_silent_owner('new', timedelta(hours=49))
    tick = NOW.replace(minute=0)
    for _ in range(7 * 24 * 4):
        world.run(tick)
        tick += timedelta(minutes=15)
    assert sorted(intent.user_id for intent in world.sent) == ['new', UID]


def test_no_more_than_the_daily_cap_goes_out_in_one_utc_day(world: World, monkeypatch: pytest.MonkeyPatch):
    world.rule(daily_cap=10)
    world.newest[UID] = NOW - timedelta(hours=30)
    for index in range(2, 26):
        world.add_silent_owner(f'uid-{index}')
    first_day = NOW.replace(minute=0)
    outcomes = world.run(first_day)
    assert outcomes[push.SENT] == 10 and outcomes[push.DAILY_CAP] == 15
    assert len(world.sent) == 10 and len(world.claims) == 10

    # The other ticks of that hour, and of that UTC day, read no account at all.
    world.reads.clear()
    for quarter in (1, 2, 3):
        assert world.run(first_day + timedelta(minutes=15 * quarter)) == {'daily_cap_reached': 1}
    assert world.reads == [] and len(world.sent) == 10

    # Next day the cap has room again and the accounts it left out are still in their window.
    outcomes = world.run(first_day + timedelta(days=1))
    assert outcomes[push.SENT] == 10 and outcomes['already_sent'] == 10 and outcomes[push.DAILY_CAP] == 5
    assert len({intent.user_id for intent in world.sent}) == 20


def test_a_dry_run_stops_at_the_daily_cap_too_and_spends_none_of_it(world: World, monkeypatch: pytest.MonkeyPatch):
    world.rule(daily_cap=10)
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    for index in range(2, 26):
        world.add_silent_owner(f'uid-{index}')
    outcomes = world.run()
    assert outcomes[push.WOULD_SEND] == 10 and outcomes[push.DAILY_CAP] == 15
    assert world.sent == [] and world.claims == {} and world.day_counts == {}


def test_the_cap_is_counted_in_redis_so_a_second_runner_cannot_go_past_it(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    """The day's count moved after this pass read it: the atomic reserve still refuses."""
    world.rule(daily_cap=10)
    world.add_silent_owner('uid-2')
    world.day_counts[NOW.strftime('%Y-%m-%d')] = 9
    monkeypatch.setattr(push.claims, 'daily_count', lambda day: 0)
    outcomes = world.run()
    assert outcomes[push.SENT] + outcomes[push.DAILY_CAP] == 2 and outcomes[push.SENT] == 1
    assert len(world.sent) == 1 and len(world.claims) == 1


def test_an_unreadable_daily_count_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    def broken(_day: str) -> int:
        raise ConnectionError('redis down')

    monkeypatch.setattr(push.claims, 'daily_count', broken)
    with pytest.raises(ConnectionError):
        world.run()
    assert world.reads == [] and world.sent == []


def test_the_default_cap_is_a_few_times_the_measured_daily_flow():
    # Prod dry runs, 2026-12-08: the daily flow of pushable owners is well under half the cap.
    assert push.MAX_SENDS_PER_DAY == 300


# ------------------------------------------------------------------ the sent count


def test_each_delivered_push_is_counted_once_and_logged(world: World, caplog):
    before = push.SENT_TOTAL._value.get()
    with caplog.at_level(logging.INFO):
        world.run()
        world.run(NOW + timedelta(minutes=15))
    assert push.SENT_TOTAL._value.get() == before + 1
    assert caplog.text.count(f'silent_device_push sent uid={UID} silent_hours=50') == 1


def test_an_undelivered_or_dry_run_push_is_not_counted(world: World, monkeypatch: pytest.MonkeyPatch):
    before = push.SENT_TOTAL._value.get()
    world.delivered = 0
    world.run()
    world.add_silent_owner('uid-2')
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    assert world.run(NOW + timedelta(minutes=15))[push.WOULD_SEND] == 1
    assert push.SENT_TOTAL._value.get() == before


def test_the_claim_is_taken_before_the_send_and_kept_when_delivery_fails(world: World):
    world.delivered = 0
    assert world.run()['not_delivered'] == 1
    assert UID in world.claims
    world.delivered = 1
    assert world.run(NOW + timedelta(minutes=15))['already_sent'] == 1
    assert len(world.sent) == 1


@pytest.mark.parametrize('broken_call', ['account_claimed', 'reserve_daily_slot', 'claim_account'])
def test_a_redis_failure_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch, broken_call: str):
    def broken(*_args: Any) -> bool:
        raise ConnectionError('redis down')

    monkeypatch.setattr(push.claims, broken_call, broken)
    assert world.run()['error'] == 1
    assert world.sent == []


# ------------------------------------------------------------------ judged again just before the push


@pytest.mark.parametrize(
    'fresh, reason',
    [
        (_user(notifications_enabled=False), 'notifications_off'),
        (_user(subscription={'cancel_at_period_end': True}), 'cancelled'),
        (_user(subscription={'plan': 'basic'}), 'free_plan'),
        (_user(subscription={'current_period_end': int(NOW.timestamp()) - 1}), 'period_closed'),
        (_user(time_zone='Europe/Kyiv'), 'not_send_hour'),
        (None, 'free_plan'),
    ],
)
@pytest.mark.parametrize('mode', ['on', 'dry_run'])
def test_a_change_after_the_scan_is_seen_before_the_push(
    world: World, monkeypatch: pytest.MonkeyPatch, fresh: Optional[Dict[str, Any]], reason: str, mode: str
):
    """Opted out, cancelled or moved after the pass read the paid accounts: no push, and nothing spent."""
    monkeypatch.setenv(push.MODE_ENV, mode)
    world.fresh[UID] = fresh
    outcomes = world.run()
    assert outcomes[reason] == 1 and outcomes[push.SENT] == 0 and outcomes[push.WOULD_SEND] == 0
    assert world.sent == [] and world.claims == {} and world.day_counts == {}


def _slow_read(world: World, monkeypatch: pytest.MonkeyPatch, seconds: float, step: str = 'newest') -> None:
    """One step of the account's check takes ``seconds`` of the pass's clock: its conversation read
    (``newest``), the read of the account just before the push (``fresh``), or the Redis claim (``claim``)."""
    clock = {'at': 0.0}
    monkeypatch.setattr(push, 'monotonic', lambda: clock['at'])
    setattr(
        world,
        {'newest': 'on_newest_read', 'fresh': 'on_fresh_read', 'claim': 'on_claim', 'dispatch': 'on_dispatch_read'}[
            step
        ],
        lambda: clock.update(at=seconds),
    )


@pytest.mark.parametrize('step', ['newest', 'fresh'])
def test_a_pass_that_runs_over_utc_midnight_takes_from_the_new_days_pushes(
    world: World, monkeypatch: pytest.MonkeyPatch, step: str
):
    """Adelaide is 10:29 at 23:59 UTC. The push is taken 40 s later, on the next UTC date, and counts there."""
    world.rule(daily_cap=10)
    start = datetime(2026, 12, 2, 23, 59, 30, tzinfo=timezone.utc)
    world.users[UID] = _user(time_zone='Australia/Adelaide')
    world.newest[UID] = start - timedelta(hours=30)
    _slow_read(world, monkeypatch, 40.0, step)
    assert world.run(start)[push.SENT] == 1
    assert world.day_counts == {'2026-12-03': 1}
    world.on_newest_read = world.on_fresh_read = None

    # The new day is already full: yesterday's room, which this pass read at its start, buys nothing.
    world.add_silent_owner('uid-2')
    world.users['uid-2'] = _user(time_zone='Australia/Adelaide')
    world.day_counts['2026-12-03'] = 10
    _slow_read(world, monkeypatch, 40.0)
    outcomes = world.run(start)
    assert outcomes[push.DAILY_CAP] == 1 and outcomes['already_sent'] == 1
    assert len(world.sent) == 1 and '2026-12-02' not in world.day_counts


def test_the_room_left_is_the_new_days_once_the_pass_crosses_utc_midnight(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    """Two of yesterday's three used, none of today's: the accounts reached after midnight get today's three."""
    world.rule(daily_cap=3)
    monkeypatch.setattr(push, '_BATCH_SIZE', 1)
    start = datetime(2026, 12, 2, 23, 59, 30, tzinfo=timezone.utc)
    world.users.clear()
    for index in range(4):
        world.add_silent_owner(f'uid-{index}')
        world.users[f'uid-{index}'] = _user(time_zone='Australia/Adelaide')
        world.newest[f'uid-{index}'] = start - timedelta(hours=30)
    world.day_counts['2026-12-02'] = 2
    _slow_read(world, monkeypatch, 40.0)
    outcomes = world.run(start)
    assert outcomes[push.SENT] == 3 and outcomes[push.DAILY_CAP] == 1
    assert world.day_counts['2026-12-02'] == 2 and world.day_counts['2026-12-03'] >= 3


@pytest.mark.parametrize('step', ['newest', 'fresh'])
@pytest.mark.parametrize('time_zone, start', [
    ('America/Los_Angeles', NOW.replace(minute=59, second=30)),
    ('Asia/Kolkata', datetime(2026, 12, 2, 5, 29, 30, tzinfo=timezone.utc)),
    ('Asia/Kathmandu', datetime(2026, 12, 2, 5, 14, 30, tzinfo=timezone.utc)),
])  # fmt: skip
def test_a_push_reached_after_the_10_oclock_hour_ended_is_not_sent(
    world: World, monkeypatch: pytest.MonkeyPatch, step: str, time_zone: str, start: datetime
):
    world.users[UID] = _user(time_zone=time_zone)
    world.newest[UID] = start - timedelta(hours=30)
    _slow_read(world, monkeypatch, 40.0, step)
    outcomes = world.run(start)  # 10:59:30 local
    assert outcomes['not_send_hour'] == 1
    assert world.sent == [] and world.claims == {} and world.day_counts == {}


@pytest.mark.parametrize('mode', ['on', 'dry_run'])
@pytest.mark.parametrize('step', ['newest', 'fresh'])
def test_a_worker_that_gets_there_after_the_cutoff_takes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, mode: str, step: str
):
    monkeypatch.setenv(push.MODE_ENV, mode)
    _slow_read(world, monkeypatch, push.PASS_BUDGET_SECONDS + push.CLAIM_GRACE_SECONDS, step)
    outcomes = world.run()
    assert outcomes[push.PAST_CUTOFF] == 1 and outcomes[push.WOULD_SEND] == 0
    assert world.sent == [] and world.claims == {} and world.day_counts == {}


@pytest.mark.parametrize('late, start, time_zone', [
    (85.0, NOW, 'America/Los_Angeles'),  # past the cutoff
    (40.0, datetime(2026, 12, 2, 23, 59, 30, tzinfo=timezone.utc), 'Australia/Adelaide'),  # the UTC date changed
    (40.0, NOW.replace(minute=59, second=30), 'America/Los_Angeles'),  # the 10:00 hour ended
])  # fmt: skip
def test_a_slow_claim_sends_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, late: float, start: datetime, time_zone: str
):
    """Redis answered late: the slot and the claim stay spent, and no push leaves."""
    world.users[UID] = _user(time_zone=time_zone)
    world.newest[UID] = start - timedelta(hours=30)
    _slow_read(world, monkeypatch, late, 'claim')
    assert world.run(start)[push.PAST_CUTOFF] == 1
    assert world.sent == [] and UID in world.claims


def test_the_cutoff_comes_before_the_job_gives_up_on_the_pass():
    assert push.PASS_BUDGET_SECONDS + push.CLAIM_GRACE_SECONDS < push.PASS_TIMEOUT_SECONDS


@pytest.mark.parametrize('hook', ['on_newest_read', 'on_fresh_read', 'on_claim'])
def test_a_worker_still_reading_when_the_job_gives_up_sends_nothing_afterwards(
    world: World, monkeypatch: pytest.MonkeyPatch, hook: str
):
    """A real executor thread held past the job's timeout, in either read or in the Redis claim:
    when the call returns, no push leaves."""
    monkeypatch.setattr(push, 'run_blocking', real_run_blocking)
    # The pass's clock is the test's: it stands still while the worker is held and is past the
    # job's timeout when the worker is let go. No real-time budget is raced.
    clock = {'at': 0.0}
    monkeypatch.setattr(push, 'monotonic', lambda: clock['at'])
    held, release, finished = threading.Event(), threading.Event(), threading.Event()
    results: List[str] = []

    def hold() -> None:
        held.set()
        assert release.wait(10)

    setattr(world, hook, hold)
    consider = push._consider

    def watched(*args: Any) -> str:
        try:
            results.append(consider(*args))
            return results[-1]
        finally:
            finished.set()

    monkeypatch.setattr(push, '_consider', watched)

    async def the_job() -> None:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(push.run_silent_device_push(NOW), timeout=0.3)
        assert held.is_set() and not finished.is_set()
        clock['at'] = push.PASS_TIMEOUT_SECONDS
        release.set()
        assert await asyncio.get_running_loop().run_in_executor(None, finished.wait, 10)

    asyncio.run(the_job())
    assert results == [push.PAST_CUTOFF]
    assert world.sent == []
    if hook != 'on_claim':
        assert world.claims == {} and world.day_counts == {}


# ------------------------------------------------------------------ local time


def test_it_only_ever_goes_out_in_the_10_oclock_hour_never_in_quiet_hours():
    """Every common time zone, every half hour of one day and every hour of a DST-change day.

    The quarter-hour zones are covered tick by tick in the test below.
    """
    zones = [pytz.timezone(name) for name in pytz.common_timezones]
    for day, step in (
        (datetime(2026, 12, 2, tzinfo=timezone.utc), 30),
        (datetime(2026, 3, 8, tzinfo=timezone.utc), 60),
    ):
        for minutes in range(0, 24 * 60, step):
            tick = day + timedelta(minutes=minutes)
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
    world.add_silent_owner('uid-2')
    real = push.notification_db.get_newest_conversation

    def flaky(uid: str) -> Optional[NewestConversation]:
        if uid == UID:
            raise TimeoutError('firestore')
        return real(uid)

    monkeypatch.setattr(push.notification_db, 'get_newest_conversation', flaky)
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
        world.add_silent_owner(f'uid-{index}')
    clock = iter(range(1000))
    monkeypatch.setattr(push, 'monotonic', lambda: float(next(clock)))
    monkeypatch.setattr(push, 'PASS_BUDGET_SECONDS', 1.5)
    # This clock moves a second per reading and a batch reads it three times an account: leave the
    # batch that started inside the budget room to finish.
    monkeypatch.setattr(push, 'CLAIM_GRACE_SECONDS', 60.0)
    for quarter in range(4):
        world.run(NOW.replace(minute=15 * quarter))
    assert len({intent.user_id for intent in world.sent}) == 32


def test_the_paid_plan_read_has_a_ceiling_and_says_so_when_it_is_hit(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog
):
    limits: List[int] = []
    real = push.notification_db.get_paid_plan_users

    def spy(limit: int) -> list:
        limits.append(limit)
        return real(limit)

    monkeypatch.setattr(push.notification_db, 'get_paid_plan_users', spy)
    world.run()
    assert limits == [push.MAX_PAID_ACCOUNTS_PER_PASS] == [20000]
    assert 'paid_accounts_truncated' not in caplog.text

    monkeypatch.setattr(push, 'MAX_PAID_ACCOUNTS_PER_PASS', 1)
    with caplog.at_level(logging.ERROR):
        world.run(NOW + timedelta(minutes=15))
    assert 'silent_device_push paid_accounts_truncated limit=1' in caplog.text


# ------------------------------------------------------------------ the claim and the reads


class _FakeRedis:
    def __init__(self) -> None:
        self.calls: List[Any] = []
        self.keys: Dict[str, int] = {}
        self.counters: Dict[str, str] = {}

    def set(self, key: str, value: str, nx: bool = False, ex: Optional[int] = None) -> Optional[bool]:
        self.calls.append(('set', key, value, nx, ex))
        if nx and key in self.keys:
            return None
        self.keys[key] = ex or 0
        return True

    def exists(self, key: str) -> int:
        return int(key in self.keys)

    def get(self, key: str) -> Optional[str]:
        return self.counters.get(key)

    def pipeline(self) -> '_FakePipeline':
        return _FakePipeline(self)


class _FakePipeline:
    def __init__(self, redis: _FakeRedis) -> None:
        self.redis, self.queued = redis, []

    def incr(self, key: str) -> None:
        self.queued.append(('incr', key))

    def expire(self, key: str, seconds: int) -> None:
        self.queued.append(('expire', key, seconds))

    def execute(self) -> List[Any]:
        self.redis.calls.append(('pipeline', self.queued))
        results: List[Any] = []
        for step in self.queued:
            if step[0] == 'incr':
                count = int(self.redis.counters.get(step[1]) or 0) + 1
                self.redis.counters[step[1]] = str(count)
                results.append(count)
            else:
                results.append(True)
        return results


def test_the_claim_is_one_atomic_set_that_lasts_the_gap(monkeypatch: pytest.MonkeyPatch):
    fake = _FakeRedis()
    monkeypatch.setattr(push.claims.redis_db, 'r', fake)
    assert push.claims.account_claimed(UID) is False
    assert push.claims.claim_account(UID, 604800) is True
    assert push.claims.claim_account(UID, 604800) is False
    assert push.claims.account_claimed(UID) is True
    assert fake.calls[0] == ('set', f'users:{UID}:silent_device_push', '1', True, 604800)
    assert int(push.MIN_GAP.total_seconds()) == 604800


def test_the_daily_slot_is_one_atomic_increment_that_expires(monkeypatch: pytest.MonkeyPatch):
    fake = _FakeRedis()
    monkeypatch.setattr(push.claims.redis_db, 'r', fake)
    day, key = '2026-12-02', 'silent_device_push:day:2026-12-02'
    assert push.claims.daily_count(day) == 0
    assert [push.claims.reserve_daily_slot(day, 2) for _ in range(3)] == [True, True, False]
    assert push.claims.daily_count(day) == 3
    assert push.claims.daily_count('2026-12-03') == 0
    assert fake.calls[0] == ('pipeline', [('incr', key), ('expire', key, 172800)])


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


def test_the_reads_ask_for_paid_plans_the_account_again_and_its_newest_conversation():
    import database.notifications as db

    created = datetime(2026, 11, 30, tzinfo=timezone.utc)
    ended = created + timedelta(minutes=20)
    pieces = [{'recording_id': 'rec-0'}, {'recording_id': 'rec-9', 'start': 0.0}, {'recording_id': 'rec-0'}]
    client = _Firestore(
        [_Doc('a', {'subscription': {'plan': 'plus'}})],
        [_Doc('c1', {'created_at': created, 'finished_at': ended, 'source': 'omi', 'client_platform': 'ios'})],
        [_Doc('c2', {'created_at': created, 'source': 'omi', 'recording_pieces': pieces})],
        # Words from a phone capture that left no audio piece: named by the card's own list.
        [
            _Doc(
                'c2b',
                {
                    'created_at': created,
                    'source': 'omi',
                    'recording_pieces': [{'recording_id': 'rec-pendant'}],
                    'v3_recording_ids': ['rec-phone', 'rec-pendant'],
                },
            )
        ],
        [_Doc('c3', {'source': 'omi'})],
        [],
    )
    assert db.get_paid_plan_users(500, firestore_client=client) == [('a', {'subscription': {'plan': 'plus'}})]
    assert db.get_newest_conversation('a', firestore_client=client) == NewestConversation(ended, 'omi', 'ios', ())
    assert db.get_newest_conversation('a', firestore_client=client) == NewestConversation(
        created, 'omi', None, ('rec-0', 'rec-9')
    )
    assert db.get_newest_conversation('a', firestore_client=client) == NewestConversation(
        created, 'omi', None, ('rec-phone', 'rec-pendant')
    )
    assert db.get_newest_conversation('a', firestore_client=client) is None
    assert db.get_newest_conversation('a', firestore_client=client) is None

    paid, newest = client.queries[0], client.queries[1]
    assert paid[0] == 'users'
    plan_filter = paid[1][0][2]['filter']
    assert (plan_filter.field_path, plan_filter.op_string) == ('subscription.plan', 'in')
    assert plan_filter.value == ['architect', 'operator', 'plus', 'unlimited', 'unlimited_v2']
    assert 'basic' not in plan_filter.value
    assert [op[0] for op in paid[1]] == ['where', 'limit', 'select'] and paid[1][1][1] == (500,)
    assert newest[0] == 'users/a/conversations'
    assert [op[0] for op in newest[1]] == ['order_by', 'limit', 'select']
    assert newest[1][0][1] == ('created_at',) and newest[1][0][2] == {'direction': 'DESCENDING'}
    assert newest[1][2][1] == (
        [
            'created_at',
            'finished_at',
            'recorded_end',
            'source',
            'client_platform',
            'recording_pieces',
            'v3_recording_ids',
            'pre_pairing_quarantined',
            'home_hidden_reason',
        ],
    )


class _UserDoc:
    def __init__(self, data: Optional[dict]) -> None:
        self.exists, self._data = data is not None, data

    def to_dict(self) -> Optional[dict]:
        return self._data


class _UserRef:
    def __init__(self, data: Optional[dict], asked: list) -> None:
        self._data, self._asked = data, asked

    def get(self, field_paths: Any = None) -> _UserDoc:
        self._asked.append(field_paths)
        return _UserDoc(self._data)


class _Users:
    def __init__(self, data: Optional[dict]) -> None:
        self.data, self.asked = data, []

    def collection(self, name: str) -> '_Users':
        assert name == 'users'
        return self

    def document(self, uid: str) -> _UserRef:
        return _UserRef(self.data, self.asked)


def test_the_account_is_read_again_with_the_same_fields_the_scan_reads():
    import database.notifications as db

    there = _Users({'notifications_enabled': False})
    assert db.get_silent_device_user('a', firestore_client=there) == {'notifications_enabled': False}
    assert there.asked == [db._SILENT_DEVICE_USER_FIELDS]
    assert db.get_silent_device_user('a', firestore_client=_Users(None)) is None


class _Recordings:
    def __init__(self, data: Optional[dict]) -> None:
        self.data, self.asked, self.path = data, [], []

    def collection(self, name: str) -> '_Recordings':
        self.path.append(name)
        return self

    def document(self, doc_id: str) -> '_Recordings':
        self.path.append(doc_id)
        return self

    def get(self, field_paths: Any = None) -> _UserDoc:
        self.asked.append(field_paths)
        return _UserDoc(self.data)


@pytest.mark.parametrize(
    'recording, proven',
    [
        ({'source': 'omi', 'client_platform': 'ios'}, True),
        ({'source': 'friend', 'client_platform': 'android'}, True),
        ({'source': 'omi'}, False),  # default-tagged: no phone app behind it
        ({'source': 'omi', 'client_platform': 'macos'}, False),
        ({'source': 'phone', 'client_platform': 'ios'}, False),
        (None, False),  # the recording is gone
    ],
)
def test_a_server_cut_conversation_is_proven_by_the_recording_it_was_cut_from(recording: Optional[dict], proven: bool):
    import database.notifications as db

    there = _Recordings(recording)
    assert db.recording_relayed_by_phone_app('a', 'rec-9', firestore_client=there) is proven
    assert there.asked == [['source', 'client_platform']]
    assert there.path == ['users', 'a', 'conversations', 'rec-9']
    assert db.recording_relayed_by_phone_app('a', None, firestore_client=_Recordings(recording)) is False


def test_morning_frozen_membership_lower_tenth_is_control():
    boundary = (1 << 256) // 10
    assert push.morning.arm_for(f'{boundary - 1:064x}') == 'control'
    assert push.morning.arm_for(f'{boundary:064x}') == 'test'
    assert push.morning.arm_for('f' * 64) == 'test'


def test_edu_arm_is_the_rule_the_email_sequence_uses():
    import hashlib

    arms = {}
    for index in range(2000):
        uid = f'uid-{index}'
        bucket = int(hashlib.sha256(f'wear-trial-edu-v1:{uid}'.encode()).hexdigest(), 16) % 100
        arms[uid] = 'control' if bucket < 10 else 'test'
        assert push.morning.edu_arm_for(uid) == arms[uid]
    assert 150 < sum(arm == 'control' for arm in arms.values()) < 250


def test_a_closed_tests_winner_gives_every_trial_the_lessons(monkeypatch: pytest.MonkeyPatch):
    import hashlib

    uid = next(f'uid-{n}' for n in range(1000) if push.morning.edu_arm_for(f'uid-{n}') == 'control')
    start = int(push.morning.EDU_CUTOVER)
    roster = {hashlib.sha256(f'{uid}:sub_1'.encode()).hexdigest(): [start, start + 7 * 86400]}
    at = datetime.fromtimestamp(start + 3600, tz=timezone.utc)
    for variant, arm in ((None, 'control'), ('test', 'test'), ('typo', 'control')):
        resolved = push.morning.omi_flags.Resolved(True, variant=variant)
        monkeypatch.setattr(push.morning.omi_flags, 'resolve', lambda key, uid, r=resolved: r)
        member = push.morning.member(roster, uid, {'subscription': {'stripe_subscription_id': 'sub_1'}}, at)
        assert (member.key, member.arm) == ('wear-trial-edu-v1', arm)


LA = pytz.timezone('America/Los_Angeles')
# 08:30 in Los Angeles on NOW's local day: NOW is trial day 1.
TRIAL_START = int((NOW - timedelta(hours=2)).timestamp())


def test_trial_day_one_is_the_first_send_hour_after_the_trial_started():
    day = push.morning.trial_day
    assert day(TRIAL_START, NOW, LA) == 1
    assert day(TRIAL_START, NOW + timedelta(days=4), LA) == 5
    # Started at 10:05 local: that hour had begun, so the next morning is day 1.
    late = int(LA.localize(datetime(2026, 12, 2, 10, 5)).timestamp())
    assert day(late, NOW, LA) == 0
    assert push.morning.lesson_for(late, NOW, 'America/Los_Angeles') is None
    assert day(late, NOW + timedelta(days=1), LA) == 1


def test_lessons_are_eight_distinct_days_then_the_use_case_tips_rotate():
    built_in = config.BUILT_IN_LESSONS
    count, tips = len(built_in.lessons), [(tip.title, tip.body) for tip in built_in.tips]
    lessons = [
        push.morning.lesson_for(TRIAL_START, NOW + timedelta(days=offset), 'America/Los_Angeles')
        for offset in range(count + 2 * len(tips))
    ]
    assert [lesson.number for lesson in lessons] == list(range(1, len(lessons) + 1))
    first = lessons[:count]
    assert count >= 8 and (built_in.send_hour_local, built_in.window_days) == (10, 31)
    assert len({lesson.slug for lesson in first}) == len({lesson.title for lesson in first}) == len(first)
    assert [lesson.slug for lesson in first][:7] == [
        'wear_all_day',
        'ask_about_yesterday',
        'tasks',
        'memories',
        'omi_for_mac',
        'connect_ai',
        'habit',
    ]
    later = lessons[count:]
    assert [(lesson.title, lesson.body) for lesson in later] == tips * 2
    assert {lesson.navigate_to for lesson in later} == {'/settings/device'}
    for lesson in lessons:
        # Plain copy: nothing an owner said, no long dash, no price or offer.
        text = f'{lesson.title} {lesson.body}'
        assert '\u2014' not in text and '\u2013' not in text and '$' not in text
        assert len(lesson.title) <= 40 and len(lesson.body) <= 110
        assert lesson.navigate_to.startswith('/')


def test_lesson_links_are_routes_the_app_opens():
    routes = (ROOT_DIR / 'app/lib/pages/home/home_deep_links.dart').read_text()
    for route in sorted(config.ALLOWED_ROUTES):
        alias = route.strip('/').split('/')[0]
        assert f"case '{alias}':" in routes or f"'{alias}' ||" in routes, route
    for message in config.BUILT_IN_LESSONS.lessons + config.BUILT_IN_LESSONS.tips:
        assert message.route in config.ALLOWED_ROUTES, message.id


@pytest.fixture
def morning_world(world: World, monkeypatch: pytest.MonkeyPatch):
    import hashlib
    from types import SimpleNamespace

    digest = hashlib.sha256(f'{UID}:sub_1'.encode()).hexdigest()
    members = {digest: [TRIAL_START, int((NOW + timedelta(days=2, hours=1)).timestamp())]}
    state = SimpleNamespace(
        arm='test', members=members, events=[], sent_days=set(), assigned=set(), accept=True, payload=None, had=[]
    )
    monkeypatch.setattr(push.morning, 'roster', lambda at: state.members)

    def snapshot() -> Snapshot:
        # The rule as the store serves it: on for everyone, with whatever payload the test wrote.
        key = push.morning.MORNING_FLAG_KEY
        morning_rule = FlagRule(key, active=True, rollout_percentage=100.0, payload=state.payload)
        return Snapshot(rules={**world.rules, key: morning_rule})

    monkeypatch.setattr(push.morning.omi_flags, 'snapshot', snapshot)
    monkeypatch.setattr(push.claims, 'lessons_had', lambda uid: list(state.had))
    monkeypatch.setattr(push.claims, 'keep_lesson', lambda uid, lesson_id: state.had.append(lesson_id))
    monkeypatch.setattr(push.morning, 'arm_for', lambda key: state.arm)
    monkeypatch.setattr(push.morning, 'edu_arm_for', lambda uid: state.arm)
    monkeypatch.setattr(push.claims, 'morning_assigned', lambda uid, key: (uid, key) in state.assigned)
    monkeypatch.setattr(push.claims, 'mark_morning_assigned', lambda uid, arm, key: state.assigned.add((uid, key)))

    def claim(uid, local, utc, cap):
        # At or above the 3,000 members the publisher refuses a roster at.
        assert cap == push.morning.MAX_LESSONS_PER_DAY >= 3000
        if (uid, local) in state.sent_days:
            return False
        state.sent_days.add((uid, local))
        world.claims[uid] = world.now + timedelta(days=7)
        return True

    def emit(**event):
        state.events.append(event)
        return state.accept

    monkeypatch.setattr(push.claims, 'claim_morning', claim)
    monkeypatch.setattr(push.morning, 'emit_product_event', emit)
    return state


def test_lesson_goes_every_trial_day_wearing_or_not_and_ends_with_the_trial(world, morning_world):
    world.newest[UID] = NOW - timedelta(minutes=40)
    assert world.run()['morning_sent'] == 1
    world.run(NOW + timedelta(minutes=15))
    world.newest[UID] = NOW - timedelta(hours=30)
    world.run(NOW + timedelta(days=1))
    world.run(NOW + timedelta(days=2))
    assert [e['event'] for e in morning_world.events] == ['$feature_flag_called'] + [push.morning.RESULT] * 3
    exposure = morning_world.events[0]['properties']
    assert exposure['$feature_flag'] == 'wear-trial-morning-v1' and exposure['$feature_flag_response'] == 'test'
    assert exposure['$feature/wear-trial-morning-v1'] == 'test' and exposure['trial_day'] == 1
    results = [e['properties'] for e in morning_world.events[1:]]
    assert [r['lesson'] for r in results] == [1, 2, 3]
    assert [r['lesson_id'] for r in results] == ['wear_all_day', 'ask_about_yesterday', 'tasks']
    assert all(r['outcome'] == 'sent' and r['accepted'] and r['treatment'] and r['daily'] for r in results)
    assert all(r['experiment'] == 'wear-trial-morning-v1' for r in results)
    assert [s.title for s in world.sent] == ['Wear Omi all day', 'Ask Omi about yesterday', 'Omi keeps your tasks']
    assert [s.data['navigate_to'] for s in world.sent] == ['/conversations', '/chat', '/action-items']
    assert all(s.source == 'wear_morning' and s.data['_wear_morning'] == '1' for s in world.sent)
    # The trial is over: no lesson, no result, and the account is an ordinary one again.
    world.claims.clear()
    world.newest[UID] = NOW + timedelta(days=3) - timedelta(minutes=5)
    assert world.run(NOW + timedelta(days=3))['recorded_recently'] == 1
    assert len(world.sent) == 3 and len(morning_world.events) == 4


@pytest.mark.parametrize('newest', ['unproven', 'other_source', 'none'])
def test_lesson_does_not_ask_the_newest_conversation_for_proof(world, morning_world, newest):
    """The roster proved the pendant. A conversation still being recorded names no platform yet,
    and that cost 12 owners who were wearing it their tip on 2026-12-17 (``no_pendant_proof``)."""
    if newest == 'unproven':
        world.last_from[UID] = ('omi', None)
        world.recordings[UID] = ()
    elif newest == 'other_source':
        world.last_from[UID] = ('phone', 'ios')
    else:
        world.newest[UID] = None
    outcomes = world.run()
    assert outcomes['morning_sent'] == 1 and outcomes['no_pendant_proof'] == 0
    assert [s.title for s in world.sent] == ['Wear Omi all day']
    assert not any(read.startswith('paired:') for read in world.reads)


def test_lessons_go_when_the_usual_reminders_have_used_their_day(world, morning_world):
    world.day_counts['2026-12-02'] = push.MAX_SENDS_PER_DAY
    world.add_silent_owner('other')
    outcomes = world.run()
    assert outcomes['morning_sent'] == 1 and outcomes[push.DAILY_CAP] == 1
    assert [s.user_id for s in world.sent] == [UID]
    assert world.day_counts['2026-12-02'] == push.MAX_SENDS_PER_DAY


def test_a_full_day_with_no_roster_still_reads_nothing(world, morning_world):
    morning_world.members = {}
    world.day_counts['2026-12-02'] = push.MAX_SENDS_PER_DAY
    assert world.run() == {'daily_cap_reached': 1}
    assert world.reads == []


def test_lesson_failed_delivery_is_reported_with_its_outcome(world, morning_world):
    world.delivered = 0
    assert world.run()[push.NOT_DELIVERED] == 1
    result = morning_world.events[-1]['properties']
    assert result['outcome'] == 'not_delivered' and result['accepted'] is False and result['lesson'] == 1


def test_trial_started_at_or_after_the_cutover_is_measured_under_the_edu_key(world, morning_world, monkeypatch):
    monkeypatch.setattr(push.morning, 'EDU_CUTOVER', TRIAL_START)
    world.run()
    exposure, result = (e['properties'] for e in morning_world.events)
    assert exposure['$feature_flag'] == 'wear-trial-edu-v1' and exposure['$feature/wear-trial-edu-v1'] == 'test'
    assert result['experiment'] == 'wear-trial-edu-v1' and result['$feature/wear-trial-edu-v1'] == 'test'
    assert morning_world.assigned == {(UID, 'wear-trial-edu-v1')}
    monkeypatch.setattr(push.morning, 'EDU_CUTOVER', TRIAL_START + 1)
    assert push.morning.member(morning_world.members, UID, _user(), NOW).key == 'wear-trial-morning-v1'


def test_a_trial_that_runs_for_months_gets_a_month_of_lessons(world, morning_world):
    key = next(iter(morning_world.members))
    morning_world.members[key] = [TRIAL_START, TRIAL_START + 372 * 86400]
    world.users[UID] = _user(subscription={'current_period_end': TRIAL_START + 372 * 86400})
    member = push.morning.member
    assert member(morning_world.members, UID, world.users[UID], NOW + timedelta(days=30)) is not None
    assert member(morning_world.members, UID, world.users[UID], NOW + timedelta(days=31)) is None
    # From then on it is an ordinary account: silent for two days, it gets the usual reminder.
    world.newest[UID] = NOW + timedelta(days=31) - timedelta(hours=50)
    assert world.run(NOW + timedelta(days=31))[push.SENT] == 1
    assert world.sent[-1].body == push.PUSH_BODY and not morning_world.events


# ------------------------------------------------------------------ the lessons' payload


def _lesson(lesson_id: str, title: str, route: str = '/conversations', **more: Any) -> Dict[str, Any]:
    return {'id': lesson_id, 'title': title, 'body': f'{title}, in a sentence.', 'route': route, **more}


def test_the_payload_says_which_lessons_go_and_when(world, morning_world, caplog):
    morning_world.payload = json.dumps(
        {
            'send_hour_local': 9,
            'window_days': 2,
            'lessons': [_lesson('first', 'A first lesson', '/chat'), _lesson('second', 'A second lesson')],
            'tips': [],
        }
    )
    # 10:30 is no longer this member's hour; 09:30 is.
    assert world.run()['not_send_hour'] == 1 and not world.sent
    with caplog.at_level(logging.INFO):
        assert world.run(NOW - timedelta(hours=1))['morning_sent'] == 1
    assert (world.sent[0].title, world.sent[0].body) == ('A first lesson', 'A first lesson, in a sentence.')
    assert world.sent[0].data['navigate_to'] == '/chat'
    assert 'wear_morning config source=payload fingerprint=' in caplog.text
    assert ' lessons=2 tips=0 send_hour_local=9 window_days=2' in caplog.text
    assert world.run(NOW + timedelta(hours=23))['morning_sent'] == 1 and world.sent[-1].title == 'A second lesson'
    # Two days of lessons, as the payload says: the third morning it is an ordinary account.
    world.claims.clear()
    world.newest[UID] = NOW + timedelta(days=2)
    outcomes = world.run(NOW + timedelta(days=2, hours=-1))
    assert outcomes['morning_sent'] == 0 and len(world.sent) == 2
    assert morning_world.had == ['first', 'second']


def test_the_same_lessons_written_out_change_nothing(world, morning_world, caplog):
    written = config.lessons_payload(config.BUILT_IN_LESSONS)
    morning_world.payload = json.dumps(written)
    plan = push.morning.plan()
    assert plan.source == config.PAYLOAD
    assert (plan.lessons, plan.tips) == (config.BUILT_IN_LESSONS.lessons, config.BUILT_IN_LESSONS.tips)
    with caplog.at_level(logging.INFO):
        for days in range(3):
            world.run(NOW + timedelta(days=days))
    assert [s.title for s in world.sent] == ['Wear Omi all day', 'Ask Omi about yesterday', 'Omi keeps your tasks']
    assert f'wear_morning config source=payload fingerprint={config.fingerprint(written)} ' in caplog.text


def test_an_edited_list_never_sends_a_lesson_again(world, morning_world):
    assert world.run()['morning_sent'] == 1
    assert morning_world.had == ['wear_all_day']
    # The list is turned round: the lesson this member had is now the second day's.
    morning_world.payload = json.dumps(
        {
            'lessons': [
                _lesson('tasks', 'Tasks'),
                _lesson('wear_all_day', 'Wear it, in new words'),
                _lesson('memories', 'Memories'),
            ],
            'tips': [_lesson('tip_a', 'A tip', '/settings/device')],
        }
    )
    assert world.run(NOW + timedelta(days=1))['morning_sent'] == 1
    assert world.sent[-1].title == 'Memories'
    # Day three's lesson was sent yesterday and nothing comes after it: a tip, not a lesson again.
    assert world.run(NOW + timedelta(days=2))['morning_sent'] == 1
    assert [s.title for s in world.sent] == ['Wear Omi all day', 'Memories', 'A tip']
    assert morning_world.had == ['wear_all_day', 'memories', 'tip_a']


def test_a_trial_from_before_the_ids_were_kept_had_the_lessons_of_its_earlier_days(morning_world):
    assert push.morning.IDS_KEPT_FROM == int(datetime(2026, 12, 23, tzinfo=timezone.utc).timestamp())
    had = push.morning.lessons_had
    assert had(UID, push.morning.IDS_KEPT_FROM - 1, 1) == set()
    assert had(UID, push.morning.IDS_KEPT_FROM - 1, 3) == {'wear_all_day', 'ask_about_yesterday'}
    assert had(UID, push.morning.IDS_KEPT_FROM, 3) == set()
    morning_world.had.append('tasks')
    assert had(UID, push.morning.IDS_KEPT_FROM, 3) == {'tasks'}


def test_a_moved_send_hour_sends_no_second_lesson_the_same_day(world, morning_world):
    assert world.run()['morning_sent'] == 1
    morning_world.payload = json.dumps({'send_hour_local': 11})
    assert world.run(NOW + timedelta(hours=1))['morning_claim_declined'] == 1
    assert len(world.sent) == 1 and morning_world.had == ['wear_all_day']
    # The next day, in the new hour, the next lesson.
    assert world.run(NOW + timedelta(days=1))['not_send_hour'] == 1
    assert world.run(NOW + timedelta(days=1, hours=1))['morning_sent'] == 1
    assert world.sent[-1].title == 'Ask Omi about yesterday'


def test_a_lesson_is_in_the_account_language_when_the_payload_has_it(world, morning_world):
    text = {'es': {'title': 'Lleva Omi todo el dia', 'body': 'Ponte Omi esta manana.'}}
    morning_world.payload = json.dumps({'lessons': [_lesson('wear_all_day', 'Wear Omi all day', text=text)]})
    world.users[UID] = _user(language='es')
    world.run()
    assert (world.sent[0].title, world.sent[0].body) == ('Lleva Omi todo el dia', 'Ponte Omi esta manana.')
    # Any other language, and an account with none, reads the default text.
    morning_world.payload = json.dumps(
        {
            'lessons': [
                _lesson('wear_all_day', 'Wear Omi all day', text=text),
                _lesson('next', 'The next one', text=text),
            ]
        }
    )
    world.users[UID] = _user(language='de')
    world.run(NOW + timedelta(days=1))
    assert world.sent[-1].title == 'The next one'


@pytest.mark.parametrize(
    'payload, field',
    [
        ('{', 'payload'),
        ('{"send_hour": 9}', 'payload'),
        ('{"send_hour_local": 23}', 'send_hour_local'),
        ('{"window_days": 0}', 'window_days'),
        ('{"lessons": []}', 'lessons'),
        (json.dumps({'lessons': [_lesson('a', 'A page the app does not open', '/billing')]}), 'lessons[0].route'),
        (json.dumps({'lessons': [_lesson('a', 'One'), _lesson('a', 'Two')]}), 'lessons'),
    ],
)
def test_a_lessons_payload_that_does_not_read_is_refused_whole(
    world, morning_world, monkeypatch, caplog, payload, field
):
    fallbacks = []
    monkeypatch.setattr(push.morning, 'record_fallback', lambda **fields: fallbacks.append(fields))
    morning_world.payload = payload
    with caplog.at_level(logging.INFO):
        assert world.run()['morning_sent'] == 1
    # The built-in lessons at the built-in hour, said at error level and counted.
    assert world.sent[0].title == 'Wear Omi all day'
    assert f'wear_morning payload_refused field={field}' in caplog.text
    assert 'wear_morning config source=built_in' in caplog.text and 'does not open' not in caplog.text
    assert [(f['component'], f['from_mode'], f['to_mode'], f['outcome']) for f in fallbacks] == [
        ('feature_flags', 'wear_trial_lessons_payload', 'wear_trial_lessons_built_in', 'degraded')
    ]


def test_cutover_is_december_18_utc():
    assert push.morning.EDU_CUTOVER == int(datetime(2026, 12, 18, tzinfo=timezone.utc).timestamp())


def test_morning_control_keeps_the_usual_reminder_and_its_rules(world, morning_world):
    morning_world.arm = 'control'
    world.newest[UID] = NOW - timedelta(minutes=10)
    assert world.run()['recorded_recently'] == 1
    assert not world.sent and morning_world.assigned
    # Silent a day later, but nothing vouches for a pendant: the usual reminder asks for proof.
    world.last_from[UID] = ('omi', None)
    assert world.run(NOW + timedelta(days=1))['no_pendant_proof'] == 1
    world.paired.add(UID)
    world.run(NOW + timedelta(days=2))
    assert [s.body for s in world.sent] == [push.PUSH_BODY]
    assert world.sent[0].data == push.PUSH_DATA
    result = morning_world.events[-1]['properties']
    assert result['treatment'] is False and result['lesson'] is None and result['outcome'] == 'sent'


def test_morning_no_exposure_no_lesson(world, morning_world):
    morning_world.accept = False
    assert world.run()['morning_not_assigned'] == 1
    assert not world.sent and not world.claims and not morning_world.assigned


@pytest.mark.parametrize('change', ['notifications', 'cancel', 'other_sub', 'delete', 'token'])
def test_morning_rechecks_live_eligibility(world, morning_world, change):
    if change == 'notifications':
        world.fresh[UID] = _user(notifications_enabled=False)
    elif change == 'cancel':
        world.fresh[UID] = _user(subscription={'cancel_at_period_end': True})
    elif change == 'other_sub':
        world.fresh[UID] = _user(subscription={'stripe_subscription_id': 'sub_2'})
    elif change == 'token':
        world.tokens[UID] = []
    else:
        world.deleting.add(UID)
    world.run()
    assert not world.sent and not morning_world.events


def test_lesson_is_not_sent_once_the_trial_ended_while_it_waited(world, morning_world, monkeypatch):
    """The transport asks once more right before FCM: a trial that ended meanwhile gets no lesson."""
    clock = {'at': 100.0}
    monkeypatch.setattr(push, 'monotonic', lambda: clock['at'])
    key = next(iter(morning_world.members))
    morning_world.members[key] = [TRIAL_START, int(NOW.timestamp()) + 5]
    world.on_dispatch_read = lambda: clock.update(at=clock['at'] + 10)
    assert world.run()[push.PAST_CUTOFF] == 1
    assert not world.sent and morning_world.events[-1]['properties']['outcome'] == push.PAST_CUTOFF


def test_morning_roster_stale_and_wrong_clock_never_activate(monkeypatch, caplog):
    from unittest.mock import MagicMock

    from database import omi_flags as store

    client = MagicMock()
    monkeypatch.setattr(store, 'flags_client', lambda: client)
    snapshot = MagicMock()
    monkeypatch.setattr(push.morning.omi_flags, 'snapshot', lambda: snapshot)
    fallbacks = []
    monkeypatch.setattr(push.morning, 'record_fallback', lambda **fields: fallbacks.append(fields))
    row = client.collection.return_value.document.return_value.get.return_value
    for age in (0, 5399, 5400, -1):
        row.to_dict.return_value = {'as_of': NOW.timestamp() - age, 'members': {'hash': [1, 2]}}
        assert bool(push.morning.roster(NOW)) == (0 <= age < 5400)
    # A publisher that stopped is said at error level and counted, every pass.
    assert len(fallbacks) == 2 and fallbacks[0]['outcome'] == 'degraded'
    assert 'wear_morning roster_stale age_seconds=5400' in caplog.text
    row.to_dict.side_effect = TimeoutError()
    assert not push.morning.roster(NOW)
    assert len(fallbacks) == 3 and 'wear_morning roster_unavailable error_type=TimeoutError' in caplog.text


def test_morning_transport_expires_and_replaces_yesterdays_lesson_only(world, morning_world, monkeypatch):
    import json
    import utils.notifications as transport

    payloads = []
    monkeypatch.setattr(transport, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(
        transport, '_send_messages', lambda messages: payloads.extend(json.loads(str(m)) for m in messages)
    )
    monkeypatch.setattr(transport, '_collect_send_results', lambda response, tokens: (len(tokens), []))
    world.run()
    world.run(NOW + timedelta(days=1))
    before = int(datetime.now(timezone.utc).timestamp())
    for intent in world.sent:
        transport.send_notification_result(UID, intent.title, intent.body, dict(intent.data), tokens=['token'])
    transport.send_notification_result(UID, 'Usual reminder', push.PUSH_BODY, push.PUSH_DATA, tokens=['token'])
    first, second, usual = payloads
    assert first['notification']['title'] != second['notification']['title']
    assert first['data'] == {'type': 'wear_lesson', 'navigate_to': '/conversations'}
    assert second['data'] == {'type': 'wear_lesson', 'navigate_to': '/chat'}
    tag = first['android']['collapse_key']
    for payload in (first, second):
        assert payload['android']['ttl'] == '3600s'
        assert payload['android']['collapse_key'] == payload['apns']['headers']['apns-collapse-id'] == tag
        assert payload['webpush']['headers']['Topic'] == tag
        assert payload['webpush']['headers']['TTL'] == '3600'
        expires = int(payload['apns']['headers']['apns-expiration'])
        assert before + 3600 <= expires <= int(datetime.now(timezone.utc).timestamp()) + 3600
    assert usual['android']['collapse_key'] != tag
    assert 'ttl' not in usual['android']
    assert 'apns-expiration' not in usual['apns']['headers']
    assert 'TTL' not in usual['webpush']['headers']


# ------------------------------------------------------------------ the rule: the switch and the payload

_BUILT_IN_FINGERPRINT = push.push_config.fingerprint_of(push.RULE_KEY, push.BUILT_IN)


def test_with_no_rule_the_pass_says_it_ran_on_the_built_in_values(world: World, caplog):
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    assert (
        f'silent_device_push config source=built_in fingerprint={_BUILT_IN_FINGERPRINT} '
        'send_hour_local=10 daily_cap=300 silent_hours=24-72'
    ) in caplog.text


def test_the_built_in_values_written_as_a_payload_send_the_same_push(world: World, caplog):
    world.rule(**push.push_config.silent_device_payload(push.BUILT_IN))
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    (intent,) = world.sent
    assert (intent.title, intent.body) == ("Omi hasn't heard anything for 2 days", 'Tap to check it.')
    assert dict(intent.data) == push.PUSH_DATA
    assert f'silent_device_push config source=payload fingerprint={_BUILT_IN_FINGERPRINT} ' in caplog.text


def test_the_payload_sets_what_the_push_says_and_where_it_opens(world: World):
    world.rule(
        title_one_day='A quiet day', title_days='{days} quiet days', body='Open the device page.', route='/settings'
    )
    world.add_silent_owner('uid-2')
    world.run()
    said = {intent.user_id: (intent.title, intent.body, dict(intent.data)) for intent in world.sent}
    opens = {'type': 'silent_device', 'navigate_to': '/settings'}
    assert said == {
        UID: ('2 quiet days', 'Open the device page.', opens),
        'uid-2': ('A quiet day', 'Open the device page.', opens),
    }


def test_an_account_gets_the_push_in_its_language_when_the_payload_has_it(world: World):
    world.rule(text={'es': {'title_one_day': 'Un día', 'title_days': '{days} días', 'body': 'Toca para revisarlo.'}})
    world.users[UID] = _user(language='es-MX')
    world.add_silent_owner('uid-2')
    world.users['uid-2'] = _user(language='fr')
    world.run()
    said = {intent.user_id: (intent.title, intent.body) for intent in world.sent}
    assert said == {
        UID: ('2 días', 'Toca para revisarlo.'),
        'uid-2': ("Omi hasn't heard anything for a day", 'Tap to check it.'),
    }


def test_the_payload_moves_the_send_hour(world: World):
    world.rule(send_hour_local=11)
    assert world.run() == {'not_send_hour': 1}
    assert world.run(NOW + timedelta(hours=1))[push.SENT] == 1


def test_a_send_hour_moved_during_the_day_sends_no_second_push(world: World):
    assert world.run()[push.SENT] == 1
    world.rule(send_hour_local=12, body='Second copy.')
    assert world.run(NOW + timedelta(hours=2)) == {'already_sent': 1}
    assert len(world.sent) == 1


def test_the_payload_moves_the_hours_of_silence(world: World):
    world.rule(silent_after_hours=48, silent_until_hours=120)
    world.add_silent_owner('uid-2', timedelta(hours=30))
    world.add_silent_owner('uid-3', timedelta(hours=100))
    outcomes = world.run()
    assert outcomes[push.SENT] == 2 and outcomes['recorded_recently'] == 1
    assert sorted(intent.user_id for intent in world.sent) == [UID, 'uid-3']
    assert {intent.user_id: intent.title for intent in world.sent}['uid-3'] == "Omi hasn't heard anything for 4 days"


def test_a_payload_that_does_not_read_leaves_the_push_as_it_was(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    fallbacks: List[Dict[str, Any]] = []
    monkeypatch.setattr(push.push_rule, 'record_fallback', lambda **fields: fallbacks.append(fields))
    # One field reads and one does not: none of it is used.
    world.rule(body='New body.', send_hour_local=23)
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    assert world.sent[0].body == 'Tap to check it.'
    assert 'silent_device_push payload_refused field=send_hour_local' in caplog.text
    assert f'silent_device_push config source=built_in fingerprint={_BUILT_IN_FINGERPRINT} ' in caplog.text
    assert [(f['component'], f['from_mode'], f['to_mode'], f['outcome']) for f in fallbacks] == [
        ('feature_flags', 'silent_device_push_payload', 'silent_device_push_built_in', 'degraded')
    ]


def test_an_inactive_rule_turns_the_push_off(world: World):
    world.rule(active=False)
    assert push.mode() == 'off' and world.run() is None
    assert world.reads == [] and world.sent == [] and world.claims == {}


def test_a_dry_run_rule_makes_the_pass_a_dry_run(world: World):
    world.rule(variant='dry_run', daily_cap=100)
    assert push.mode() == 'dry_run'
    assert world.run()[push.WOULD_SEND] == 1
    assert world.sent == [] and world.claims == {} and world.day_counts == {}


@pytest.mark.parametrize('variant', [None, 'dry_run'])
def test_the_env_var_off_is_off_whatever_the_rule_says(world: World, monkeypatch: pytest.MonkeyPatch, variant):
    world.rule(variant=variant)
    monkeypatch.setenv(push.MODE_ENV, 'off')
    assert push.mode() == 'off' and world.run() is None
    assert world.reads == [] and world.sent == []


def test_an_active_rule_never_raises_a_dry_run_env_to_on(world: World, monkeypatch: pytest.MonkeyPatch):
    world.rule()
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    assert push.mode() == 'dry_run'
    assert world.run()[push.WOULD_SEND] == 1 and world.sent == []


# ------------------------------------------------------------------ accounts that asked for deletion


def test_a_marked_account_gets_no_push_until_the_mark_is_cleared(world: World) -> None:
    world.add_silent_owner('other')
    world.marks.uids = {UID}
    outcomes = world.run()
    assert [intent.user_id for intent in world.sent] == ['other']
    assert outcomes['mass_send_skipped'] == 1 and world.marks.loads == 1
    world.marks.uids = set()
    world.run()
    assert [intent.user_id for intent in world.sent] == ['other', UID]


def test_no_push_goes_out_while_the_marks_cannot_be_read(world: World) -> None:
    world.marks.readable = False
    assert world.run()['mass_send_skipped'] == 1 and world.sent == []


def test_a_marked_account_gets_no_trial_lesson(world: World, morning_world: Any) -> None:
    world.newest[UID] = NOW - timedelta(minutes=40)
    world.marks.uids = {UID}
    assert world.run()['mass_send_skipped'] == 1 and world.sent == []
    world.marks.uids = set()
    assert world.run()['morning_sent'] == 1
