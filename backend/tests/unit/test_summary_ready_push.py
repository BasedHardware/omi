"""The summary-ready push: who gets it, how often, what it says, and where its tap lands."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

import utils.other.summary_ready_push as push
from database.summary_ready_push import EarlyConversation
from utils.notification_dispatch import NotificationDispatchOutcome, NotificationDispatchStatus, NotificationKind
from utils.omi_flags import FlagRule, Snapshot


def _write_rule(
    monkeypatch: pytest.MonkeyPatch, active: bool = True, variant: Optional[str] = None, **payload: Any
) -> None:
    """Write this push's Omi rule, its payload carrying the given fields."""
    key = push.RULE_KEY
    rule = FlagRule(
        key, active=active, rollout_percentage=100.0, variant=variant, payload=json.dumps(payload) if payload else None
    )
    monkeypatch.setattr(push.push_rule.omi_flags, 'snapshot', lambda: Snapshot(rules={key: rule}))


# 10:30 in Los Angeles (PST, UTC-8): outside quiet hours.
NOW = datetime(2026, 12, 2, 18, 30, tzinfo=timezone.utc)
UID = 'uid-1'


def _conv(
    conversation_id: str,
    created_ago: timedelta = timedelta(hours=2),
    summary_ago: Optional[timedelta] = timedelta(minutes=10),
    *,
    at: datetime = NOW,
    **overrides: Any,
) -> EarlyConversation:
    fields: Dict[str, Any] = dict(
        id=conversation_id,
        created_at=at - created_ago,
        discarded=False,
        hidden=False,
        locked=False,
        source='omi',
        status='completed',
        summary_completed_at=(at - summary_ago).timestamp() if summary_ago is not None else None,
        summary_stored=summary_ago is not None,
        title='Planning with Anna',
        topics=3,
        tasks=2,
    )
    fields.update(overrides)
    return EarlyConversation(**fields)


class World:
    """The reads and writes the pass makes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = NOW
        self.users: Dict[str, Dict[str, Any]] = {UID: {'time_zone': 'America/Los_Angeles', 'fcm_token': 'legacy'}}
        self.rows: Dict[str, List[EarlyConversation]] = {UID: [_conv('c1')]}
        self.fresh_user: Dict[str, Optional[Dict[str, Any]]] = {}
        self.fresh_rows: Dict[str, Optional[EarlyConversation]] = {}
        self.tokens: Dict[str, List[str]] = {UID: ['token-1']}
        self.deleting: set[str] = set()
        self.conversation_claims: set[str] = set()
        self.slot_claims: set[str] = set()
        # The pass's monotonic clock, in seconds; hooks move it while a read or a claim is in flight.
        self.clock = 1000.0
        self.on_fresh_read: Any = None
        self.on_claim: Any = None
        self.on_transport: Any = None
        # Pushes the transport asked the sender about and was told no.
        self.declined: List[Any] = []
        self.account_counts: Dict[str, int] = {}
        self.settled: set[str] = set()
        self.day_counts: Dict[str, int] = {}
        self.sent: List[Any] = []
        self.delivered = 1
        self.reads: List[str] = []
        self.redis_down = False

        async def run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
            return fn(*args)

        def signups(since: datetime, limit: int) -> list:
            self.reads.append('users')
            assert since == self.now - push.SIGNUP_LOOKBACK
            return list(self.users.items())[:limit]

        def has_fresh_summary(uid: str, since: float) -> bool:
            self.reads.append(f'fresh?:{uid}')
            return any((row.summary_completed_at or 0) >= since for row in self.rows.get(uid, []))

        def first_conversations(uid: str, limit: int) -> List[EarlyConversation]:
            self.reads.append(f'rows:{uid}')
            return self.rows.get(uid, [])[:limit]

        def fresh_user(uid: str) -> Optional[Dict[str, Any]]:
            return self.fresh_user[uid] if uid in self.fresh_user else self.users.get(uid)

        def fresh_row(uid: str, conversation_id: str) -> Optional[EarlyConversation]:
            if self.on_fresh_read is not None:
                self.on_fresh_read()
            key = f'{uid}:{conversation_id}'
            if key in self.fresh_rows:
                return self.fresh_rows[key]
            return next((row for row in self.rows.get(uid, []) if row.id == conversation_id), None)

        def redis(fn: Any) -> Any:
            def wrapped(*args: Any) -> Any:
                if self.redis_down:
                    raise ConnectionError('redis down')
                return fn(*args)

            return wrapped

        def claim_conversation(uid: str, conversation_id: str) -> bool:
            key = f'{uid}:{conversation_id}'
            if key in self.conversation_claims:
                return False
            self.conversation_claims.add(key)
            return True

        def claim_slot(uid: str, slot: int) -> bool:
            key = f'{uid}:{slot}'
            if key in self.slot_claims:
                return False
            self.slot_claims.add(key)
            return True

        def reserve_account_slot(uid: str, cap: int) -> bool:
            if self.on_claim is not None:
                self.on_claim()
            self.account_counts[uid] = self.account_counts.get(uid, 0) + 1
            return self.account_counts[uid] <= cap

        def reserve_daily_slot(day: str, cap: int) -> bool:
            self.day_counts[day] = self.day_counts.get(day, 0) + 1
            return self.day_counts[day] <= cap

        def dispatch(intent: Any) -> NotificationDispatchOutcome:
            # As the real transport does: its reads first, then the sender's last word, then FCM.
            if self.on_transport is not None:
                self.on_transport()
            if intent.before_send is not None and not intent.before_send():
                self.declined.append(intent)
                return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=0)
            self.sent.append(intent)
            return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=self.delivered)

        monkeypatch.setattr(push, 'run_blocking', run_blocking)
        monkeypatch.setattr(push.summary_db, 'get_recent_signups', signups)
        monkeypatch.setattr(push, 'monotonic', lambda: self.clock)
        monkeypatch.setattr(push.summary_db, 'has_fresh_summary', has_fresh_summary)
        monkeypatch.setattr(push.summary_db, 'get_first_conversations', first_conversations)
        monkeypatch.setattr(push.summary_db, 'get_summary_ready_user', fresh_user)
        monkeypatch.setattr(push.summary_db, 'get_early_conversation', fresh_row)
        monkeypatch.setattr(push.notification_db, 'get_all_tokens', lambda uid, **_k: list(self.tokens.get(uid, [])))
        monkeypatch.setattr(push, 'account_deletion_blocks_user_work', lambda uid: uid in self.deleting)
        monkeypatch.setattr(push.claims, 'account_settled', redis(lambda uid: uid in self.settled))
        monkeypatch.setattr(push.claims, 'mark_account_settled', redis(self.settled.add))
        monkeypatch.setattr(
            push.claims, 'conversation_claimed', redis(lambda uid, cid: f'{uid}:{cid}' in self.conversation_claims)
        )
        monkeypatch.setattr(push.claims, 'claim_conversation', redis(claim_conversation))
        monkeypatch.setattr(push.claims, 'slot_claimed', redis(lambda uid, slot: f'{uid}:{slot}' in self.slot_claims))
        monkeypatch.setattr(push.claims, 'claim_slot', redis(claim_slot))
        monkeypatch.setattr(push.claims, 'reserve_account_slot', redis(reserve_account_slot))
        monkeypatch.setattr(push.claims, 'reserve_daily_slot', redis(reserve_daily_slot))
        monkeypatch.setattr(push.claims, 'daily_count', redis(lambda day: self.day_counts.get(day, 0)))
        monkeypatch.setattr(push, 'dispatch_notification', dispatch)
        monkeypatch.setenv(push.MODE_ENV, 'on')

    def writes(self) -> int:
        return (
            len(self.conversation_claims)
            + len(self.slot_claims)
            + sum(self.account_counts.values())
            + len(self.settled)
        )

    def run(self, at: Optional[datetime] = None) -> Any:
        if at is not None:
            self.now = at
        return asyncio.run(push.run_summary_ready_push(self.now))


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
    monkeypatch.setenv(push.MODE_ENV, 'off')
    assert world.run() is None
    assert world.reads == [] and world.sent == [] and world.writes() == 0


def test_dry_run_logs_and_writes_no_claim(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    with caplog.at_level(logging.INFO):
        outcomes = world.run()
    assert outcomes[push.WOULD_SEND] == 1
    assert world.sent == [] and world.writes() == 0 and world.day_counts == {}
    assert f'summary_ready_push dry_run would_send uid={UID} conversation_id=c1' in caplog.text


def test_dry_run_of_an_account_past_its_window_writes_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.rows[UID] = [_conv('c1', created_ago=timedelta(days=15))]
    assert world.run()['past_window'] == 1
    assert world.writes() == 0


# ------------------------------------------------------------------ who gets it


def test_a_fresh_summary_is_pushed_with_its_real_content(world: World, caplog):
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    [intent] = world.sent
    assert intent.title == 'Your summary is ready'
    assert intent.body == '3 topics and 2 tasks from Planning with Anna'
    assert intent.kind == NotificationKind.SUMMARY_READY
    assert intent.data == {'type': 'summary_ready', 'conversation_id': 'c1', 'navigate_to': '/conversation/c1'}
    assert f'summary_ready_push sent uid={UID} conversation_id=c1' in caplog.text


@pytest.mark.parametrize(
    'title, topics, tasks, body',
    [
        ('Planning with Anna', 1, 1, '1 topic and 1 task from Planning with Anna'),
        ('Planning with Anna', 2, 0, '2 topics from Planning with Anna'),
        ('Planning with Anna', 0, 0, 'Tap to read it.'),
        ('', 3, 2, 'Tap to read it.'),
        ('x' * 80, 1, 0, '1 topic from ' + 'x' * 57 + '...'),
    ],
)
def test_body_says_only_what_the_summary_holds(title: str, topics: int, tasks: int, body: str):
    text = push.push_body(_conv('c1', title=title, topics=topics, tasks=tasks))
    assert text == body
    assert '—' not in text and '–' not in text


@pytest.mark.parametrize(
    'override, outcome',
    [
        ({'discarded': True}, 'nothing_fresh'),
        ({'hidden': True}, 'nothing_fresh'),
        ({'source': 'onboarding'}, 'nothing_fresh'),
        ({'locked': True}, 'nothing_fresh'),
    ],
)
def test_excluded_conversations_are_never_pushed(world: World, override: Dict[str, Any], outcome: str):
    world.rows[UID] = [_conv('c1', **override)]
    assert world.run()[outcome] == 1
    assert world.sent == []


def test_only_the_first_three_kept_conversations_count(world: World):
    # A discarded and an onboarding row do not take a place; the fourth kept one is out.
    world.rows[UID] = [
        _conv('d', created_ago=timedelta(hours=9), discarded=True),
        _conv('o', created_ago=timedelta(hours=8), source='onboarding'),
        _conv('a', created_ago=timedelta(hours=7), summary_ago=timedelta(hours=5)),
        _conv('b', created_ago=timedelta(hours=6), summary_ago=timedelta(hours=4)),
        _conv('c', created_ago=timedelta(hours=5), summary_ago=None),
        _conv('fourth', created_ago=timedelta(hours=1)),
    ]
    assert world.run()['nothing_fresh'] == 1
    assert world.sent == []


def test_a_summary_from_before_the_fresh_hour_is_not_announced(world: World):
    world.rows[UID] = [_conv('c1', summary_ago=timedelta(minutes=61))]
    assert world.run()['nothing_fresh'] == 1


def test_a_summary_with_no_commit_time_is_not_pushed(world: World):
    world.rows[UID] = [_conv('c1', summary_completed_at=None, summary_stored=True)]
    assert world.run()['nothing_fresh'] == 1


def test_an_account_past_14_days_of_its_first_conversation_gets_nothing_and_is_settled(world: World):
    world.rows[UID] = [_conv('old', created_ago=timedelta(days=14, minutes=1)), _conv('c1')]
    assert world.run()['past_window'] == 1
    assert world.sent == [] and UID in world.settled
    world.reads.clear()
    assert world.run()['settled'] == 1
    assert f'rows:{UID}' not in world.reads


@pytest.mark.parametrize(
    'user, outcome',
    [
        ({'time_zone': 'America/Los_Angeles', 'notifications_enabled': False}, 'notifications_off'),
        ({}, 'time_zone_unknown'),
        ({'time_zone': 'Mars/Olympus'}, 'time_zone_unknown'),
    ],
)
def test_account_refusals(world: World, user: Dict[str, Any], outcome: str):
    world.users[UID] = user
    assert world.run()[outcome] == 1
    assert world.reads == ['users']


@pytest.mark.parametrize('local_hour', [22, 23, 0, 7])
def test_quiet_hours_send_nothing(world: World, local_hour: int):
    at = datetime(2026, 12, 2, local_hour, 30, tzinfo=timezone.utc)
    world.users[UID] = {'time_zone': 'UTC'}
    world.rows[UID] = [_conv('c1', at=at)]
    assert world.run(at)['quiet_hours'] == 1
    assert world.sent == []


@pytest.mark.parametrize('local_hour', [8, 21])
def test_edges_of_the_day_send(world: World, local_hour: int):
    at = datetime(2026, 12, 2, local_hour, 0, tzinfo=timezone.utc)
    world.users[UID] = {'time_zone': 'UTC'}
    world.rows[UID] = [_conv('c1', at=at)]
    assert world.run(at)[push.SENT] == 1


def test_no_token_and_pending_deletion_send_nothing(world: World):
    world.tokens[UID] = []
    assert world.run()['no_push_token'] == 1
    world.tokens[UID] = ['t']
    world.deleting.add(UID)
    assert world.run()['account_deletion'] == 1
    assert world.sent == [] and world.writes() == 0


# ------------------------------------------------------------------ read again before the push


def test_notifications_turned_off_since_the_listing_stops_the_push(world: World):
    world.fresh_user[UID] = {'time_zone': 'America/Los_Angeles', 'notifications_enabled': False}
    assert world.run()['notifications_off'] == 1
    assert world.sent == [] and world.writes() == 0


@pytest.mark.parametrize(
    'fresh, outcome',
    [
        (None, 'conversation_gone'),
        ({'hidden': True}, 'conversation_excluded'),
        ({'locked': True}, 'conversation_locked'),
    ],
)
def test_conversation_changed_since_the_listing_stops_the_push(world: World, fresh: Any, outcome: str):
    world.fresh_rows[f'{UID}:c1'] = None if fresh is None else _conv('c1', **fresh)
    assert world.run()[outcome] == 1
    assert world.sent == [] and world.writes() == 0


# ------------------------------------------------------------------ how often


def test_once_per_conversation(world: World):
    assert world.run()[push.SENT] == 1
    assert world.run(NOW + timedelta(minutes=15))['already_sent'] == 1
    assert len(world.sent) == 1


def test_one_push_per_account_per_pass_then_the_next(world: World):
    world.rows[UID] = [_conv('c1', created_ago=timedelta(hours=3)), _conv('c2', created_ago=timedelta(hours=2))]
    assert world.run()[push.SENT] == 1
    assert world.run(NOW + timedelta(minutes=15))[push.SENT] == 1
    assert [intent.data['conversation_id'] for intent in world.sent] == ['c1', 'c2']


def test_never_more_than_three_per_account(world: World):
    world.account_counts[UID] = push.FIRST_CONVERSATIONS
    assert world.run()['account_cap'] == 1
    assert world.sent == [] and UID in world.settled


def test_daily_cap_holds(world: World, monkeypatch: pytest.MonkeyPatch):
    _write_rule(monkeypatch, daily_cap=2)
    for n in range(2, 6):
        uid = f'uid-{n}'
        world.users[uid] = {'time_zone': 'America/Los_Angeles'}
        world.rows[uid] = [_conv(f'c{n}')]
        world.tokens[uid] = [f't{n}']
    outcomes = world.run()
    assert outcomes[push.SENT] == 2
    assert len(world.sent) == 2
    assert world.run(NOW + timedelta(minutes=15))['daily_cap_reached'] == 1


def test_an_undelivered_push_keeps_its_claim(world: World):
    world.delivered = 0
    assert world.run()[push.NOT_DELIVERED] == 1
    world.delivered = 1
    assert world.run(NOW + timedelta(minutes=15))['already_sent'] == 1


# ------------------------------------------------------------------ Redis failure


def test_redis_down_sends_nothing(world: World):
    world.redis_down = True
    with pytest.raises(ConnectionError):
        world.run()
    assert world.sent == []


def test_redis_failing_mid_pass_sends_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    def broken(*_args: Any) -> bool:
        raise ConnectionError('redis down')

    monkeypatch.setattr(push.claims, 'claim_conversation', broken)
    assert world.run()['error'] == 1
    assert world.sent == []


# ------------------------------------------------------------------ what is read off a stored row


def test_stored_row_is_read_with_the_app_visibility_rule():
    from database.summary_ready_push import _early_conversation

    created = NOW - timedelta(hours=1)
    base = {
        'created_at': created,
        'status': 'completed',
        'source': 'omi',
        'summary_completed_at': (NOW - timedelta(minutes=5)).timestamp(),
        'user_title': 'Lunch with Anna',
        'structured': {'title': 'Lunch', 'sections': [{}, {}], 'action_items': [{}]},
    }
    row = _early_conversation('c1', dict(base))
    assert row is not None
    assert (row.title, row.topics, row.tasks, row.hidden, row.summary_stored) == ('Lunch with Anna', 2, 1, False, True)
    for hiding in ({'recording': True}, {'deleted': True}, {'home_hidden': True}, {'status': 'failed'}):
        hidden = _early_conversation('c1', {**base, **hiding})
        assert hidden is not None and hidden.hidden, hiding
    assert _early_conversation('c1', {**base, 'created_at': None}) is None
    unsummarized = _early_conversation('c1', {**base, 'summary_completed_at': None})
    assert unsummarized is not None and not unsummarized.summary_stored


def test_the_released_mark_reaches_a_card_made_from_the_recording():
    from database import summary_ready_push as db

    base = {'created_at': NOW, 'status': 'completed', 'source': 'omi'}
    docs = {
        'released': {**base, 'recording': True, 'go_batch_cover_released': True},
        'plain': {**base, 'recording': True},
        'card': {**base, 'v3_recording_ids': ['plain', 'released']},
        'other': {**base, 'v3_recording_ids': ['plain']},
    }

    class Client:
        path = ''

        def collection(self, _name: str) -> Client:
            return self

        def order_by(self, _field: str) -> Client:
            return self

        def limit(self, _count: int) -> Client:
            return self

        def document(self, doc_id: str) -> Client:
            ref = Client()
            ref.path = doc_id
            return ref

        def snapshot(self, doc_id: str) -> SimpleNamespace:
            return SimpleNamespace(id=doc_id, exists=doc_id in docs, to_dict=lambda: docs.get(doc_id))

        def get(self) -> SimpleNamespace:
            return self.snapshot(self.path)

        def stream(self) -> List[SimpleNamespace]:
            return [self.snapshot(doc_id) for doc_id in docs]

        def get_all(self, refs: List[Client], field_paths: List[str]) -> List[SimpleNamespace]:
            assert field_paths == ['go_batch_cover_released']
            return [self.snapshot(ref.path) for ref in refs]

    want = {'released': True, 'plain': False, 'card': True, 'other': False}
    rows = db.get_first_conversations(UID, 10, firestore_client=Client())
    assert {row.id: row.cover_released for row in rows} == want
    for doc_id, released in want.items():
        row = db.get_early_conversation(UID, doc_id, firestore_client=Client())
        assert row is not None and row.cover_released is released


# ------------------------------------------------------------------ the pass cutoff and send-time checks

CUTOFF = push.PASS_BUDGET_SECONDS + push._CLAIM_GRACE_SECONDS


def _advance(world: World, seconds: float) -> Any:
    def move() -> None:
        world.clock += seconds

    return move


def test_a_worker_that_reaches_admission_after_the_cutoff_takes_nothing(world: World):
    world.on_fresh_read = _advance(world, CUTOFF + 1.0)
    assert world.run()[push.PAST_CUTOFF] == 1
    assert world.sent == [] and world.writes() == 0 and world.day_counts == {}


def test_slow_redis_claims_past_the_cutoff_send_nothing_and_stay_spent(world: World):
    world.on_claim = _advance(world, CUTOFF + 1.0)
    outcomes = world.run()
    assert outcomes[push.PAST_CUTOFF] == 1 and outcomes[push.SENT] == 0
    assert world.sent == [] and world.declined == []
    assert f'{UID}:c1' in world.conversation_claims and f'{UID}:0' in world.slot_claims
    # Spent, never refunded: the next tick does not try again.
    world.on_claim = None
    assert world.run(NOW + timedelta(minutes=15))['already_sent'] == 1 and world.sent == []


def test_transport_reads_past_the_cutoff_are_declined_before_fcm(world: World):
    """The reviewer's case: the pass gave up, the worker was still in the transport's reads."""
    world.on_transport = _advance(world, CUTOFF + 1.0)
    outcomes = world.run()
    assert outcomes[push.PAST_CUTOFF] == 1 and outcomes[push.SENT] == 0
    assert world.sent == [] and len(world.declined) == 1


def test_quiet_hours_beginning_during_the_send_decline_it(world: World):
    at = datetime(2026, 12, 2, 21, 59, 50, tzinfo=timezone.utc)
    world.users[UID] = {'time_zone': 'UTC'}
    world.rows[UID] = [_conv('c1', at=at)]
    world.on_transport = _advance(world, 20.0)
    assert world.run(at)[push.PAST_CUTOFF] == 1
    assert world.sent == [] and len(world.declined) == 1


def test_a_send_that_would_land_on_the_next_utc_day_is_declined(world: World):
    # 08:59:50 in Tokyo, 23:59:50 UTC: the slot was taken against the old UTC day.
    at = datetime(2026, 12, 2, 23, 59, 50, tzinfo=timezone.utc)
    world.users[UID] = {'time_zone': 'Asia/Tokyo'}
    world.rows[UID] = [_conv('c1', at=at)]
    world.on_transport = _advance(world, 20.0)
    assert world.run(at)[push.PAST_CUTOFF] == 1
    assert world.sent == [] and world.day_counts == {'2026-12-02': 1}


def test_below_the_dispatcher_seam_a_late_token_read_never_reaches_fcm(world: World, monkeypatch: pytest.MonkeyPatch):
    """The real dispatcher and the real per-user send, with only the deletion marker, the token
    read and FCM replaced. The token read is where the worker is held past the cutoff."""
    import utils.notification_dispatch as dispatch_module
    import utils.notifications as transport

    fcm: List[Any] = []
    slow = {'on': True}

    def tokens(uid: str, **kwargs: Any) -> List[str]:
        # The pass's own check passes keyword arguments; the transport's read passes none.
        if not kwargs and slow['on']:
            world.clock += CUTOFF + 1.0
        return ['t-1']

    # One module serves both reads (database.notifications).
    monkeypatch.setattr(push.notification_db, 'get_all_tokens', tokens)
    monkeypatch.setattr(transport, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(transport, '_send_messages', lambda messages: fcm.append(messages) or [])
    monkeypatch.setattr(transport, '_collect_send_results', lambda response, tokens: (len(tokens), []))
    dispatcher = dispatch_module.NotificationDispatcher(deletion_blocks=lambda uid: False)
    monkeypatch.setattr(push, 'dispatch_notification', dispatcher.dispatch)

    outcomes = world.run()
    assert outcomes[push.PAST_CUTOFF] == 1 and outcomes[push.SENT] == 0
    assert fcm == []
    # On time, the same path does reach FCM.
    slow['on'] = False
    world.rows[UID] = [_conv('c1'), _conv('c2', created_ago=timedelta(hours=1))]
    assert world.run(NOW + timedelta(minutes=1))[push.SENT] == 1
    assert len(fcm) == 1


def test_the_cutoff_comes_before_the_job_gives_up_on_the_pass():
    assert push.PASS_BUDGET_SECONDS + push._CLAIM_GRACE_SECONDS < push.PASS_TIMEOUT_SECONDS


def test_no_batch_starts_after_the_budget(world: World):
    for n in range(2, 12):
        uid = f'uid-{n}'
        world.users[uid] = {'time_zone': 'America/Los_Angeles'}
        world.rows[uid] = [_conv(f'c{n}')]
        world.tokens[uid] = [f't{n}']
    # The first batch of 8 takes the whole budget.
    world.on_fresh_read = _advance(world, push.PASS_BUDGET_SECONDS / 8 + 0.01)
    outcomes = world.run()
    assert outcomes['deferred_budget'] == 11 - 8
    assert outcomes[push.SENT] + outcomes[push.PAST_CUTOFF] == 8


# ------------------------------------------------------------------ a card re-created under a new id


def test_a_card_recreated_under_a_new_id_is_not_announced_again(world: World):
    """The reviewer's repro: v3 (or a merge) replaces the first card with a new id and a fresh summary."""
    world.rows[UID] = [_conv('v3-old', created_ago=timedelta(hours=2))]
    assert world.run()[push.SENT] == 1
    later = NOW + timedelta(minutes=15)
    world.rows[UID] = [
        _conv('v3-old', created_ago=timedelta(hours=2), at=NOW, hidden=True),
        _conv('v3-new', created_ago=timedelta(hours=2, minutes=15), summary_ago=timedelta(minutes=5), at=later),
    ]
    assert world.run(later)['already_sent'] == 1
    assert [intent.data['conversation_id'] for intent in world.sent] == ['v3-old']


# ------------------------------------------------------------------ the cheap check first


def test_accounts_with_no_fresh_summary_cost_one_read(world: World):
    world.rows[UID] = [_conv('c1', summary_ago=timedelta(hours=3))]
    assert world.run()['nothing_fresh'] == 1
    assert world.reads == ['users', f'fresh?:{UID}']


def test_rotation_changes_every_tick():
    uids = [f'u{n}' for n in range(40)]
    first = sorted(uids, key=lambda uid: push._tick_order(uid, NOW))
    second = sorted(uids, key=lambda uid: push._tick_order(uid, NOW + timedelta(minutes=15)))
    hour_later = sorted(uids, key=lambda uid: push._tick_order(uid, NOW + timedelta(hours=1)))
    assert first[:5] != second[:5] and first[:5] != hour_later[:5]
    # Within one tick the order is stable.
    assert first == sorted(uids, key=lambda uid: push._tick_order(uid, NOW + timedelta(minutes=5)))


# ------------------------------------------------------------------ dry run readout


def test_dry_run_logs_each_pair_once_across_ticks(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    # Committed at 18:20: owned by the 18:30 tick only.
    with caplog.at_level(logging.INFO):
        counts = [world.run(NOW + timedelta(minutes=m))[push.WOULD_SEND] for m in (0, 15, 30, 45)]
    assert counts == [1, 0, 0, 0]
    assert caplog.text.count('dry_run would_send') == 1
    assert 'summary_ready_push dry_run distinct_pairs=1' in caplog.text
    assert world.writes() == 0


def test_a_dry_run_stops_at_the_room_left_today(world: World, monkeypatch: pytest.MonkeyPatch):
    """A dry run reserves nothing, so only the pass's own room keeps it at the cap."""
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    _write_rule(monkeypatch, daily_cap=2)
    for n in range(2, 6):
        uid = f'uid-{n}'
        world.users[uid] = {'time_zone': 'America/Los_Angeles'}
        world.rows[uid] = [_conv(f'c{n}')]
        world.tokens[uid] = [f't{n}']
    outcomes = world.run()
    assert outcomes[push.WOULD_SEND] == 2 and outcomes[push.DAILY_CAP] == 3


# ------------------------------------------------------------------ the signup read


class _Doc:
    def __init__(self, doc_id: str, fields: Dict[str, Any]) -> None:
        self.id = doc_id
        self._fields = fields

    def to_dict(self) -> Dict[str, Any]:
        return dict(self._fields)


class _Query:
    """Enough of a Firestore query: a range filter, an optional order, a limit. Like Firestore, a
    range-filtered query with no order is ordered by the filtered field, ascending."""

    def __init__(self, docs: List[_Doc]) -> None:
        self._docs = docs
        self._field: Optional[str] = None
        self._since: Any = None
        self._descending = False
        self._limit: Optional[int] = None

    def collection(self, _name: str) -> '_Query':
        return self

    def where(self, *, filter: Any) -> '_Query':
        self._field, self._since = filter.field_path, filter.value
        return self

    def order_by(self, field: str, direction: str = 'ASCENDING') -> '_Query':
        assert field == self._field
        self._descending = direction == 'DESCENDING'
        return self

    def limit(self, count: int) -> '_Query':
        self._limit = count
        return self

    def select(self, fields: List[str]) -> '_Query':
        self.selected = list(fields)
        return self

    def stream(self):
        assert self._field is not None
        kept = [doc for doc in self._docs if doc._fields[self._field] >= self._since]
        kept.sort(key=lambda doc: doc._fields[self._field], reverse=self._descending)
        return iter(kept[: self._limit])


def test_a_truncated_signup_read_keeps_the_newest_accounts():
    from database.summary_ready_push import get_recent_signups

    docs = [_Doc(f'u{day}', {'signup_platform_at': NOW - timedelta(days=day)}) for day in range(10)]
    users = get_recent_signups(NOW - timedelta(days=28), 3, firestore_client=_Query(docs))
    assert [uid for uid, _fields in users] == ['u0', 'u1', 'u2']


def test_a_slot_already_pushed_takes_nothing_from_the_day(world: World):
    world.slot_claims.add(f'{UID}:0')
    assert world.run()['already_sent'] == 1
    assert world.sent == [] and world.day_counts == {}


def test_the_pass_walks_accounts_in_this_ticks_order(world: World):
    uids = [f'u{n}' for n in range(12)]
    world.users = {uid: {'time_zone': 'America/Los_Angeles'} for uid in uids}
    world.rows = {}
    orders = []
    for minutes in (0, 15):
        world.reads.clear()
        world.run(NOW + timedelta(minutes=minutes))
        walked = [read.split(':', 1)[1] for read in world.reads if read.startswith('fresh?:')]
        assert walked == sorted(uids, key=lambda uid: push._tick_order(uid, NOW + timedelta(minutes=minutes)))
        orders.append(walked)
    assert orders[0] != orders[1]


# ------------------------------------------------------------------ second review's repros, fixed


def test_a_third_summary_committed_during_the_pass_is_announced_next_tick(world: World):
    """R1: a stamp later than the pass's ``now`` is "not yet", never "done"."""
    world.rows[UID] = [
        _conv('a', created_ago=timedelta(hours=9), summary_ago=timedelta(hours=5)),
        _conv('b', created_ago=timedelta(hours=8), summary_ago=timedelta(hours=4)),
        _conv('c', created_ago=timedelta(hours=1), summary_ago=timedelta(seconds=-5)),
    ]
    assert world.run()['nothing_fresh'] == 1
    assert UID not in world.settled
    assert world.run(NOW + timedelta(minutes=15))[push.SENT] == 1
    assert [intent.data['conversation_id'] for intent in world.sent] == ['c']


def test_three_old_summaries_settle_the_account(world: World):
    world.rows[UID] = [
        _conv(name, created_ago=timedelta(hours=9 - n), summary_ago=timedelta(hours=5 - n))
        for n, name in enumerate('abc')
    ]
    # The cheap check needs one fresh summary somewhere to read the rows at all.
    world.rows[UID].append(_conv('d', created_ago=timedelta(hours=1)))
    assert world.run()['first_three_done'] == 1 and UID in world.settled


def test_slow_re_reads_at_21_59_are_judged_after_them(world: World):
    """R2: admission is judged on the clock after the re-reads, so 22:00 local is already quiet."""
    at = datetime(2026, 12, 2, 21, 59, 58, tzinfo=timezone.utc)
    world.users[UID] = {'time_zone': 'UTC', 'fcm_token': 'x'}
    world.rows[UID] = [_conv('c1', at=at)]
    world.on_fresh_read = _advance(world, 5.0)
    assert world.run(at)['quiet_hours'] == 1
    assert world.sent == [] and world.writes() == 0


def test_a_worker_held_ten_minutes_in_the_re_read_sends_nothing(world: World):
    """R3."""
    world.on_fresh_read = _advance(world, 600.0)
    assert world.run()[push.PAST_CUTOFF] == 1
    assert world.sent == [] and world.writes() == 0


def test_slow_re_reads_at_23_59_utc_take_the_new_days_slot(world: World):
    """R4: the slot is counted on the UTC day the push is taken, after the re-reads."""
    at = datetime(2026, 12, 2, 23, 59, 58, tzinfo=timezone.utc)
    world.users[UID] = {'time_zone': 'America/Los_Angeles', 'fcm_token': 'x'}
    world.rows[UID] = [_conv('c1', at=at)]
    world.on_fresh_read = _advance(world, 5.0)
    assert world.run(at)[push.SENT] == 1
    assert world.day_counts == {'2026-12-03': 1}


@pytest.mark.parametrize('status', ['processing', 'in_progress', None])
def test_a_row_not_completed_is_never_pushed(world: World, status: Optional[str]):
    """R5."""
    world.rows[UID] = [_conv('c1', status=status)]
    assert world.run()['nothing_fresh'] == 1
    assert world.sent == []


def test_a_row_back_in_processing_after_the_claims_is_not_sent(world: World):
    """The conversation is read again after the claims, before the clock is taken."""
    reads = {'n': 0}

    def reprocessing() -> None:
        reads['n'] += 1
        if reads['n'] == 2:
            world.fresh_rows[f'{UID}:c1'] = _conv('c1', status='processing')

    world.on_fresh_read = reprocessing
    assert world.run()[push.PAST_CUTOFF] == 1
    assert world.sent == [] and f'{UID}:c1' in world.conversation_claims


def test_a_stamp_in_the_future_is_not_fresh():
    assert push.conversation_refusal(_conv('c1', summary_ago=timedelta(seconds=-5)), NOW) == 'summary_not_fresh'


@pytest.mark.parametrize('age', [timedelta(hours=2), timedelta(days=9)])
def test_only_audio_released_from_a_hold_is_kept_quiet(world: World, age: timedelta):
    world.rows[UID] = [_conv('c1', created_ago=age, cover_released=True)]
    assert world.run()[push.SENT] == 0 and not world.sent
    world.rows[UID] = [_conv('c1', created_ago=age)]
    assert world.run()[push.SENT] == 1


def test_a_released_summary_does_not_block_the_next_one(world: World):
    world.rows[UID] = [_conv('c1', cover_released=True), _conv('c2', created_ago=timedelta(hours=1))]
    assert world.run()[push.SENT] == 1
    assert world.sent[0].data['conversation_id'] == 'c2'


def test_the_row_read_running_out_is_counted(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(push, '_FIRST_ROWS', 4)
    world.rows[UID] = [_conv(f'h{n}', created_ago=timedelta(hours=5 - n), hidden=True) for n in range(4)] + [
        _conv('c1')
    ]
    assert world.run()['first_rows_exhausted'] == 1
    assert world.sent == []


# ------------------------------------------------------------------ the signup gate and the job wrapper


def test_signups_are_read_from_28_days_back():
    assert push.SIGNUP_LOOKBACK == timedelta(days=28)


def test_the_signup_read_filters_by_the_lookback():
    from database.summary_ready_push import get_recent_signups

    docs = [_Doc(f'u{day}', {'signup_platform_at': NOW - timedelta(days=day)}) for day in (1, 27, 29, 60)]
    users = get_recent_signups(NOW - push.SIGNUP_LOOKBACK, 100, firestore_client=_Query(docs))
    assert [uid for uid, _fields in users] == ['u1', 'u27']


def test_the_job_entry_needs_the_run_lock(world: World):
    asyncio.run(push.run_summary_ready_pass(False))
    assert world.reads == []
    asyncio.run(push.run_summary_ready_pass(True))
    assert world.reads[0] == 'users'


def test_the_job_entry_gives_up_on_a_pass_that_hangs(monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv(push.MODE_ENV, 'on')

    async def hanging(now: Any = None) -> None:
        await asyncio.Event().wait()  # never set: only the timeout ends it

    monkeypatch.setattr(push, 'run_summary_ready_push', hanging)
    monkeypatch.setattr(push, 'PASS_TIMEOUT_SECONDS', 0.5)

    async def bounded() -> None:
        # Without the entry's own timeout this outer bound fails the test instead of hanging it.
        await asyncio.wait_for(push.run_summary_ready_pass(True), timeout=5)

    with caplog.at_level(logging.ERROR):
        asyncio.run(bounded())
    assert 'summary_ready_push pass failed error_type=TimeoutError' in caplog.text


# ------------------------------------------------------------------ the Redis claims, on fakeredis


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> Any:
    import fakeredis

    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(push.claims.redis_db, 'r', client)
    return client


def _ttl_days(client: Any, key: str) -> float:
    return client.ttl(key) / 86400


def test_a_conversation_is_claimed_once_per_account(fake_redis: Any):
    claims = push.claims
    assert not claims.conversation_claimed('u1', 'c1')
    assert claims.claim_conversation('u1', 'c1') is True
    assert claims.claim_conversation('u1', 'c1') is False
    assert claims.conversation_claimed('u1', 'c1')
    # The same id under another account is that account's own claim.
    assert claims.claim_conversation('u2', 'c1') is True
    assert 29.9 < _ttl_days(fake_redis, 'summary_ready_push:conv:u1:c1') <= 30


def test_each_slot_is_claimed_once_per_account(fake_redis: Any):
    claims = push.claims
    assert [claims.claim_slot('u1', 0), claims.claim_slot('u1', 0), claims.claim_slot('u1', 1)] == [True, False, True]
    assert claims.slot_claimed('u1', 0) and not claims.slot_claimed('u1', 2)
    assert claims.claim_slot('u2', 0) is True and not claims.slot_claimed('u3', 0)
    assert 29.9 < _ttl_days(fake_redis, 'summary_ready_push:slot:u1:0') <= 30


def test_an_account_gets_at_most_three(fake_redis: Any):
    claims = push.claims
    assert [claims.reserve_account_slot('u1', 3) for _ in range(5)] == [True, True, True, False, False]
    assert claims.reserve_account_slot('u2', 3) is True
    assert 29.9 < _ttl_days(fake_redis, 'summary_ready_push:account:u1') <= 30


def test_the_daily_cap_refuses_past_it(fake_redis: Any):
    claims = push.claims
    assert [claims.reserve_daily_slot('2026-12-02', 2) for _ in range(4)] == [True, True, False, False]
    assert claims.daily_count('2026-12-02') == 4 and claims.daily_count('2026-12-03') == 0
    assert claims.reserve_daily_slot('2026-12-03', 2) is True
    assert 1.9 < _ttl_days(fake_redis, 'summary_ready_push:day:2026-12-02') <= 2


def test_the_settled_marker_is_per_account(fake_redis: Any):
    claims = push.claims
    claims.mark_account_settled('u1')
    assert claims.account_settled('u1') and not claims.account_settled('u2')
    assert 29.9 < _ttl_days(fake_redis, 'summary_ready_push:settled:u1') <= 30


def test_a_redis_error_is_not_a_claim(monkeypatch: pytest.MonkeyPatch):
    class Down:
        def __getattr__(self, _name: str) -> Any:
            raise ConnectionError('redis down')

    monkeypatch.setattr(push.claims.redis_db, 'r', Down())
    with pytest.raises(ConnectionError):
        push.claims.claim_conversation('u1', 'c1')


# ------------------------------------------------------------------ the Firestore reads


def test_a_locked_discarded_or_unfinished_row_reads_as_such():
    from database.summary_ready_push import _early_conversation

    base = {'created_at': NOW, 'status': 'completed', 'summary_completed_at': NOW.timestamp()}
    assert _early_conversation('c1', {**base, 'is_locked': True}).locked
    assert not _early_conversation('c1', dict(base)).locked
    assert _early_conversation('c1', {**base, 'discarded': True}).discarded
    assert _early_conversation('c1', {**base, 'status': 'processing'}).status == 'processing'
    # A locked conversation is never announced, whatever else it holds.
    row = _early_conversation('c1', {**base, 'is_locked': True})
    assert push.conversation_refusal(row, NOW) == 'conversation_locked'


class _Conversations:
    """users/{uid}/conversations: an order, a range filter, a limit and a projection, recorded."""

    def __init__(self, docs: List[_Doc]) -> None:
        self._docs = docs
        self.calls: List[Any] = []

    def collection(self, _name: str) -> '_Conversations':
        return self

    def document(self, _doc_id: str) -> '_Conversations':
        return self

    def order_by(self, field: str) -> '_Conversations':
        self.calls.append(('order_by', field))
        return self

    def where(self, *, filter: Any) -> '_Conversations':
        self.calls.append(('where', filter.field_path, filter.op_string, filter.value))
        return self

    def limit(self, count: int) -> '_Conversations':
        self.calls.append(('limit', count))
        return self

    def select(self, fields: List[str]) -> '_Conversations':
        self.calls.append(('select', list(fields)))
        return self

    def stream(self):
        docs = sorted(self._docs, key=lambda doc: doc.id)  # Firestore's order with none asked for
        for call in self.calls:
            if call[0] == 'order_by':
                docs.sort(key=lambda doc: doc._fields[call[1]])
            elif call[0] == 'where':
                docs = [doc for doc in docs if doc._fields.get(call[1], 0) >= call[3]]
            elif call[0] == 'limit':
                docs = docs[: call[1]]
        return iter(docs)


def test_the_first_conversations_are_the_oldest():
    from database.summary_ready_push import get_first_conversations

    # Document ids sort the other way round from creation.
    docs = [_Doc(name, {'created_at': NOW - timedelta(hours=hours)}) for name, hours in (('a', 1), ('b', 2), ('c', 3))]
    rows = get_first_conversations(UID, 2, firestore_client=_Conversations(docs))
    assert [row.id for row in rows] == ['c', 'b']


def test_the_cheap_check_reads_one_document_and_no_fields():
    from database.summary_ready_push import has_fresh_summary

    since = (NOW - timedelta(hours=1)).timestamp()
    docs = [
        _Doc('old', {'summary_completed_at': since - 1}),
        _Doc('new', {'summary_completed_at': since + 1}),
    ]
    client = _Conversations(docs)
    assert has_fresh_summary(UID, since, firestore_client=client) is True
    assert client.calls == [('where', 'summary_completed_at', '>=', since), ('limit', 1), ('select', [])]
    assert has_fresh_summary(UID, since + 2, firestore_client=_Conversations(docs)) is False


def test_the_signup_read_projects_the_push_fields_only():
    """The sign-in time is read too: the first-week silence push counts its window from it."""
    from database.summary_ready_push import get_recent_signups

    client = _Query([_Doc('u1', {'signup_platform_at': NOW})])
    get_recent_signups(NOW - timedelta(days=28), 10, firestore_client=client)
    assert client.selected == ['time_zone', 'notifications_enabled', 'fcm_token', 'signup_platform_at', 'language']


# ------------------------------------------------------------------ promises of the pass


def test_a_dry_run_that_finds_the_three_done_writes_nothing(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.rows[UID] = [
        _conv(name, created_ago=timedelta(hours=9 - n), summary_ago=timedelta(hours=5 - n))
        for n, name in enumerate('abc')
    ]
    world.rows[UID].append(_conv('d', created_ago=timedelta(hours=1)))
    assert world.run()['first_three_done'] == 1
    assert world.writes() == 0 and world.settled == set()


@pytest.mark.parametrize('mode', ['on', 'dry_run'])
def test_no_title_or_summary_text_in_any_log_line(world: World, monkeypatch: pytest.MonkeyPatch, caplog, mode: str):
    monkeypatch.setenv(push.MODE_ENV, mode)
    world.rows[UID] = [_conv('c1', title='Kestrel quarterly secret')]
    with caplog.at_level(logging.DEBUG):
        world.run()
    assert 'Kestrel' not in caplog.text and 'topics and' not in caplog.text
    assert 'conversation_id=c1' in caplog.text


def test_the_sent_counter_moves_once_per_real_send(world: World, monkeypatch: pytest.MonkeyPatch):
    def sent() -> float:
        return push.SENT_TOTAL._value.get()

    before = sent()
    assert world.run()[push.SENT] == 1
    assert sent() == before + 1
    world.rows[UID].append(_conv('c2', created_ago=timedelta(hours=1)))
    world.delivered = 0
    assert world.run()[push.NOT_DELIVERED] == 1
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    world.run(NOW + timedelta(minutes=15))
    assert sent() == before + 1


def test_a_cut_off_signup_read_is_logged(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setattr(push, 'MAX_SIGNUPS_PER_PASS', 1)
    with caplog.at_level(logging.ERROR):
        world.run()
    assert 'summary_ready_push signups_truncated limit=1' in caplog.text


def test_the_promised_ceilings():
    assert (push.MAX_SENDS_PER_DAY, push.FIRST_CONVERSATIONS, push._FIRST_ROWS, push.MAX_SIGNUPS_PER_PASS) == (
        1000,
        3,
        100,
        20000,
    )
    assert (push.WINDOW, push.FRESH_FOR) == (timedelta(days=14), timedelta(hours=1))
    # The pass takes no push after 80 s and the job gives it up at 90 s.
    assert (push.PASS_BUDGET_SECONDS, push._CLAIM_GRACE_SECONDS, push.PASS_TIMEOUT_SECONDS) == (60.0, 20.0, 90.0)


def test_a_dry_run_counts_a_summary_of_this_quarter_hour_on_the_next_tick(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog
):
    monkeypatch.setenv(push.MODE_ENV, 'dry_run')
    # Committed at 18:35, read at 18:40 (tick 18:30) and again at 18:55 (tick 18:45).
    at = NOW + timedelta(minutes=10)
    world.rows[UID] = [_conv('c1', summary_ago=timedelta(minutes=5), at=at)]
    with caplog.at_level(logging.INFO):
        assert world.run(at)[push.WOULD_SEND_REPEAT] == 1
        assert world.run(at + timedelta(minutes=15))[push.WOULD_SEND] == 1
    assert caplog.text.count('dry_run would_send') == 1


def test_only_a_first_send_counts_toward_its_keep_source_cohort(world: World, monkeypatch: pytest.MonkeyPatch):
    from utils.sync.custody_keep_metrics import OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL

    def sent(cohort: str) -> float:
        return OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL.labels(
            cohort=cohort, signal='summary_ready_push_sent'
        )._value.get()

    monkeypatch.setenv('SYNC_BRIDGE_CUSTODY_KEEPS_SOURCE_OWNERS', 'pct:100')
    before = sent('percent'), sent('other')
    assert world.run()[push.SENT] == 1
    assert (sent('percent'), sent('other')) == (before[0] + 1, before[1])
    # The repeat is claimed away before any send, so it is never counted.
    assert world.run(NOW + timedelta(minutes=15))['already_sent'] == 1
    assert (sent('percent'), sent('other')) == (before[0] + 1, before[1])


# ------------------------------------------------------------------ the rule: the switch and the payload

_BUILT_IN_FINGERPRINT = push.push_config.fingerprint_of(push.RULE_KEY, push.BUILT_IN)


def test_with_no_rule_the_pass_says_it_ran_on_the_built_in_values(world: World, caplog):
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    assert (
        f'summary_ready_push config source=built_in fingerprint={_BUILT_IN_FINGERPRINT} '
        'send_hours_local=8-22 daily_cap=1000 body_from_summary=True languages=0'
    ) in caplog.text


def test_the_built_in_values_written_as_a_payload_send_the_same_push(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog
):
    _write_rule(monkeypatch, **push.push_config.summary_ready_payload(push.BUILT_IN))
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    [intent] = world.sent
    assert (intent.title, intent.body) == ('Your summary is ready', '3 topics and 2 tasks from Planning with Anna')
    assert intent.data == {'type': 'summary_ready', 'conversation_id': 'c1', 'navigate_to': '/conversation/c1'}
    assert f'summary_ready_push config source=payload fingerprint={_BUILT_IN_FINGERPRINT} ' in caplog.text


def test_the_payload_sets_what_the_push_says_and_where_it_opens(world: World, monkeypatch: pytest.MonkeyPatch):
    _write_rule(monkeypatch, title='Recap ready', body='Open it.', route='/conversations')
    world.users['uid-2'] = {'time_zone': 'America/Los_Angeles'}
    world.rows['uid-2'] = [_conv('c2', topics=0, tasks=0)]
    world.tokens['uid-2'] = ['t2']
    assert world.run()[push.SENT] == 2
    said = {intent.user_id: (intent.title, intent.body, intent.data['navigate_to']) for intent in world.sent}
    assert said == {
        UID: ('Recap ready', '3 topics and 2 tasks from Planning with Anna', '/conversations'),
        # A summary that says too little gets the payload's plain body.
        'uid-2': ('Recap ready', 'Open it.', '/conversations'),
    }


def test_the_payload_can_keep_the_summary_out_of_the_body(world: World, monkeypatch: pytest.MonkeyPatch):
    _write_rule(monkeypatch, body_from_summary=False)
    world.run()
    assert world.sent[0].body == 'Tap to read it.'


def test_an_account_gets_the_push_in_its_language_when_the_payload_has_it(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    _write_rule(monkeypatch, text={'es': {'title': 'Tu resumen está listo', 'body': 'Toca para leerlo.'}})
    world.users[UID]['language'] = 'es'
    world.users['uid-2'] = {'time_zone': 'America/Los_Angeles', 'language': 'de'}
    world.rows['uid-2'] = [_conv('c2')]
    world.tokens['uid-2'] = ['t2']
    world.run()
    said = {intent.user_id: (intent.title, intent.body) for intent in world.sent}
    assert said == {
        # Its body as written: the English counts never go into another language's push.
        UID: ('Tu resumen está listo', 'Toca para leerlo.'),
        'uid-2': ('Your summary is ready', '3 topics and 2 tasks from Planning with Anna'),
    }


def test_the_payload_moves_the_hours_it_may_go_in(world: World, monkeypatch: pytest.MonkeyPatch):
    # 10:30 in Los Angeles.
    _write_rule(monkeypatch, send_hours_local=[12, 20])
    assert world.run()['quiet_hours'] == 1 and world.sent == []
    _write_rule(monkeypatch, send_hours_local=[9, 11])
    assert world.run()[push.SENT] == 1


def test_a_payload_that_does_not_read_leaves_the_push_as_it_was(world: World, monkeypatch: pytest.MonkeyPatch, caplog):
    fallbacks: List[Dict[str, Any]] = []
    monkeypatch.setattr(push.push_rule, 'record_fallback', lambda **fields: fallbacks.append(fields))
    # One field reads and one does not: none of it is used.
    _write_rule(monkeypatch, title='Recap ready', route='/pay')
    with caplog.at_level(logging.INFO):
        assert world.run()[push.SENT] == 1
    assert world.sent[0].title == 'Your summary is ready'
    assert 'summary_ready_push payload_refused field=route' in caplog.text
    assert f'summary_ready_push config source=built_in fingerprint={_BUILT_IN_FINGERPRINT} ' in caplog.text
    assert [(f['component'], f['from_mode'], f['to_mode'], f['outcome']) for f in fallbacks] == [
        ('feature_flags', 'summary_ready_push_payload', 'summary_ready_push_built_in', 'degraded')
    ]


def test_an_inactive_rule_turns_the_push_off(world: World, monkeypatch: pytest.MonkeyPatch):
    _write_rule(monkeypatch, active=False)
    assert push.mode() == 'off' and world.run() is None
    assert world.reads == [] and world.sent == [] and world.writes() == 0


def test_a_dry_run_rule_makes_the_pass_a_dry_run(world: World, monkeypatch: pytest.MonkeyPatch):
    _write_rule(monkeypatch, variant='dry_run')
    assert push.mode() == 'dry_run'
    assert world.run()[push.WOULD_SEND] == 1
    assert world.sent == [] and world.writes() == 0


@pytest.mark.parametrize('variant', [None, 'dry_run'])
def test_the_env_var_off_is_off_whatever_the_rule_says(world: World, monkeypatch: pytest.MonkeyPatch, variant):
    _write_rule(monkeypatch, variant=variant)
    monkeypatch.setenv(push.MODE_ENV, 'off')
    assert push.mode() == 'off' and world.run() is None
    assert world.reads == [] and world.sent == []
    # The job's entry does not even ask the rule.
    asyncio.run(push.run_summary_ready_pass(True))
    assert world.reads == []
