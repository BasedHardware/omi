"""Go-held audio of a covered owner is released: asked for in the plan's own commit, retried, and reviewed before expiry."""

import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
from types import SimpleNamespace

import fakeredis
import httpx
import pytest

from database import go_paid_release as store
from database import users as users_db
from models.users import PlanType, Subscription, SubscriptionStatus
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import subscription as subscription_utils
from utils.batch_pipeline import go_paid_release, go_session
from utils.batch_pipeline.go_session import cover_due
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.subscription import TranscriptionAllowance

NOW = 1_800_000_000.0
DAY = 24 * 3600
BOOKED = f'go_cover_released:{int(NOW // DAY)}'
FREE = {'plan': 'basic', 'status': 'active', 'current_period_end': None}


def paid(end=NOW + 7 * DAY, plan=PlanType.unlimited_v2):
    return Subscription(plan=plan, status=SubscriptionStatus.active, current_period_end=int(end))


class Account:
    """One users document and its intents in a store that refuses a read after a write in a transaction."""

    def __init__(self, monkeypatch, subscription, uid='owner'):
        self.path = ('users', uid)
        self.db = StrictFirestore({self.path: {'subscription': subscription}})
        self.before_commit = None
        self.db.project, self.db._database = 'demo-paid-release', 'test'
        monkeypatch.setattr(users_db, 'get_data_plane_firestore_client', lambda: self.db)
        monkeypatch.setattr(users_db, 'db', self.db)
        monkeypatch.setattr(users_db, 'invalidate_subscription', lambda uid: None)
        monkeypatch.setattr(users_db, 'run_transactional', self.run)

    @property
    def user(self):
        return self.db.rows[self.path]

    @property
    def intents(self):
        return [row for path, row in self.db.rows.items() if path[0] == store.COLLECTION]

    def run(self, client, body, **kwargs):
        while True:
            before = deepcopy(self.db.rows)
            result = body.to_wrap(client.transaction())
            written, self.db.rows = self.db.rows, before
            hook, self.before_commit = self.before_commit, None
            seen = deepcopy(self.user)
            if hook:
                hook()
            if self.user != seen:
                continue  # Firestore aborts and replays a transaction whose read changed
            self.db.rows = written
            return result


@pytest.fixture
def account(monkeypatch):
    return Account(monkeypatch, dict(FREE))


def webhook(account):
    users_db.update_user_subscription('owner', paid().model_dump())


def refresh(account):
    prior = Subscription.model_validate(account.user['subscription'])
    subscription_utils._persist_reconciled_subscription(
        'owner', paid(), subscription_utils.StripeSubscriptionWrite(prior, None, None)
    )


@pytest.mark.parametrize('order', [(refresh, webhook), (webhook, refresh), (webhook, webhook)])
def test_whichever_writer_saves_the_plan_first_owes_one_release(account, order):
    for write in order:
        write(account)
    [intent] = account.intents
    assert intent['uid'] == 'owner' and intent['due_at'] <= datetime.now(timezone.utc)
    assert account.user['subscription']['plan'] == PlanType.unlimited_v2


@pytest.mark.parametrize('first, second', [(refresh, webhook), (webhook, refresh)])
def test_two_writers_at_once_owe_one_release(account, first, second):
    account.before_commit = lambda: second(account)
    first(account)
    assert len(account.intents) == 1


def test_a_renewal_or_return_owes_again_and_a_free_plan_never_does(account):
    users_db.update_user_subscription('owner', paid(NOW - 1).model_dump())
    users_db.update_user_subscription('owner', paid(NOW + DAY).model_dump())
    assert len(account.intents) == 2
    users_db.update_user_subscription('owner', dict(FREE))
    assert len(account.intents) == 2


def test_a_save_that_fails_owes_nothing(account, monkeypatch):
    monkeypatch.setattr(users_db, 'run_transactional', lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError()))
    with pytest.raises(RuntimeError):
        webhook(account)
    assert account.intents == [] and account.user['subscription'] == FREE


def allowance(remaining, reason='plan_unlimited', limit=None, managed=True):
    return TranscriptionAllowance('managed' if managed else 'on_device', remaining, reason, limit_seconds=limit)


FREE_LIMIT = subscription_utils.transcription_allowance_seconds(PlanType.basic)
PLUS_LIMIT = subscription_utils.transcription_allowance_seconds(PlanType.plus)


@pytest.fixture
def workerd(monkeypatch):
    """The allowance resolver, workerd, the intents and Redis, each as plain data."""
    fake = SimpleNamespace(
        allowance={},
        calls=[],
        listed=0,
        reply={},
        rows=[],
        settled=[],
        due=[],
        redis=Ledger(),
        redis_down=False,
        enabled=True,
        fallbacks=[],
    )

    def release(uid, key, *, timeout, dry_run=False, grant=None):
        fake.calls.append((uid, grant and grant[0], dry_run))
        reply = fake.reply.get(uid, {'state': 'processing', 'chunks': 3, 'seconds': 120.0, 'held': 2, 'reopened': 1})
        if isinstance(reply, Exception):
            raise reply
        return reply

    def cover_due(after, limit):
        fake.listed += 1
        walk = sorted(uid for uid in fake.due if uid > after)[:limit]
        return [[fake.due.index(uid), uid] for uid in walk], walk[-1] if len(walk) == limit else ''

    fakes = SimpleNamespace(
        due=lambda now, limit: list(fake.rows),
        finish=lambda snapshot: fake.settled.append(('finish', snapshot.row['uid'])),
        defer=lambda snapshot, due_at, attempts, key=None: fake.settled.append(
            ('again' if key else 'defer', snapshot.row['uid'], due_at - NOW)
        ),
        new_key=lambda: 'next',
    )
    monkeypatch.setattr(go_paid_release, 'store', fakes)
    monkeypatch.setattr(go_paid_release, 'time', SimpleNamespace(time=lambda: NOW))
    monkeypatch.setattr(go_paid_release, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_paid_release, 'kill_switch', lambda name, log: fake.enabled)
    monkeypatch.setattr(go_paid_release, 'record_fallback', lambda **kwargs: fake.fallbacks.append(kwargs['outcome']))
    monkeypatch.setattr(
        go_paid_release,
        'resolve_transcription_allowance',
        lambda uid, **kwargs: fake.allowance.get(uid, allowance(None)),
    )
    monkeypatch.setattr(go_session, 'release_paid_held', release)
    monkeypatch.setattr(go_session, 'cover_due', cover_due)
    monkeypatch.setattr(go_paid_release.redis_db, 'r', FakeRedis(fake))
    return fake


class Ledger(fakeredis.FakeRedis):
    def __getitem__(self, key):
        value = self.get(key)
        return int(value) if isinstance(value, bytes) and key.startswith('go_cover_released:') else value

    def clear(self):
        self.flushdb()


class FakeRedis:
    def __init__(self, fake):
        self.fake = fake

    def __getattr__(self, name):
        if self.fake.redis_down:
            raise ConnectionError('redis down')
        return getattr(self.fake.redis, name)


class Snapshot:
    def __init__(self, uid, attempts=0, age=60):
        armed = datetime.fromtimestamp(NOW - age, tz=timezone.utc)
        self.row = {'uid': uid, 'key': f'cover-release:{uid}', 'armed_at': armed, 'attempts': attempts}

    def to_dict(self):
        return dict(self.row)


@pytest.mark.parametrize(
    'answer, sent',
    [
        (allowance(None), 'funded'),  # paid, trial, prepaid or promotion
        (allowance(None, 'marketplace_reviewer'), 'funded'),
        (allowance(None, 'trial_charge_declined'), 'funded'),
        (allowance(500, 'plan_within_allowance', PLUS_LIMIT), 500),
        (allowance(700, 'support_credit', FREE_LIMIT), 700),
        (allowance(900, 'plan_within_allowance', FREE_LIMIT), None),  # Free minutes wait for the owner's choice
        (allowance(0, 'plan_allowance_exhausted', FREE_LIMIT, managed=False), None),
    ],
)
def test_the_resolver_decides_what_is_released(workerd, answer, sent):
    workerd.rows, workerd.allowance = [Snapshot('owner')], {'owner': answer}
    assert go_paid_release.reconcile() == 1
    assert workerd.calls == ([('owner', sent, False)] if sent else [])
    assert workerd.settled == [('finish', 'owner')]


def test_a_plan_that_lapses_before_its_release_runs_releases_nothing(account, workerd):
    webhook(account)
    [intent] = account.intents
    workerd.rows = [Snapshot(intent['uid'])]
    workerd.allowance['owner'] = allowance(0, 'plan_allowance_exhausted', FREE_LIMIT, managed=False)
    go_paid_release.reconcile()
    assert workerd.calls == [] and workerd.settled == [('finish', 'owner')]


def test_a_failed_release_is_retried_until_workerd_answers(workerd):
    workerd.rows = [Snapshot('down'), Snapshot('unresolved'), Snapshot('refused', attempts=2), Snapshot('ok')]
    workerd.reply = {
        'down': GoAdmissionUnavailable('down'),
        'refused': {'state': 'unpaid', 'chunks': 0, 'seconds': 0},  # a workerd that does not read the claim
    }
    workerd.allowance['unresolved'] = allowance(0, 'allowance_unavailable', managed=False)
    assert go_paid_release.reconcile() == 1
    assert workerd.settled == [
        ('defer', 'down', 240),
        ('defer', 'unresolved', 240),
        ('defer', 'refused', 960),
        ('finish', 'ok'),
    ]
    workerd.reply, workerd.allowance, workerd.settled = {}, {}, []
    assert go_paid_release.reconcile() == 4
    assert {row[0] for row in workerd.settled} == {'finish'}


def test_a_long_backlog_is_asked_for_again_until_nothing_more_fits(workerd):
    workerd.rows = [Snapshot('owner')]
    workerd.reply['owner'] = {'state': 'processing', 'chunks': 90, 'seconds': 28800.0, 'over_limit': 40}
    assert go_paid_release.reconcile() == 1
    workerd.rows[0].row['key'] = 'next'
    workerd.reply['owner'] = {'state': 'capped', 'chunks': 0, 'seconds': 0.0, 'over_limit': 40}  # a spent allowance
    assert go_paid_release.reconcile() == 1
    assert workerd.settled == [('again', 'owner', 7200.0), ('finish', 'owner')]


def test_a_call_that_only_set_repeats_aside_is_followed_by_the_next(workerd):
    workerd.rows = [Snapshot('owner')]
    workerd.reply['owner'] = {'state': 'capped', 'chunks': 0, 'seconds': 0.0, 'over_limit': 40, 'already_recorded': 90}
    assert go_paid_release.reconcile() == 1
    assert workerd.settled == [('again', 'owner', 0.0)]


def test_a_release_whose_answer_was_lost_is_asked_for_the_rest_and_counted_in_full(workerd):
    workerd.rows = [Snapshot('owner')]
    workerd.reply['owner'] = {'state': 'processing', 'chunks': 0, 'seconds': 0.0}  # the same key, answered again
    assert go_paid_release.reconcile() == 1
    assert workerd.settled == [('again', 'owner', 7200.0)]
    assert workerd.redis[BOOKED] == 28800
    workerd.rows[0].row['key'] = 'next'
    workerd.reply['owner'] = {'state': 'none', 'chunks': 0, 'seconds': 0.0}
    assert go_paid_release.reconcile() == 1
    assert workerd.settled[-1] == ('finish', 'owner')


def test_an_intent_older_than_the_hold_is_given_up_loudly(workerd):
    workerd.rows = [Snapshot('late', age=7 * DAY)]
    assert go_paid_release.reconcile() == 0
    assert workerd.settled == [('finish', 'late')] and workerd.fallbacks == ['exhausted']


def test_the_switch_off_keeps_workerds_own_plan_read_and_makes_the_review_a_dry_run(workerd):
    workerd.enabled, workerd.rows, workerd.due = False, [Snapshot('buyer')], ['held']
    go_paid_release.reconcile()
    assert workerd.calls == [('buyer', None, False), ('held', 'funded', True)]


def test_the_review_walks_every_owner_then_answers_oldest_audio_first_and_rests(workerd, monkeypatch):
    monkeypatch.setattr(go_paid_release, 'REVIEW_PAGE', 2)
    monkeypatch.setattr(go_paid_release, 'REVIEW_LIST_OWNERS', 1)
    monkeypatch.setattr(go_paid_release, 'REVIEW_LIST_CALLS', 2)
    workerd.due = ['c', 'b', 'a']  # oldest audio first, never sorted by name
    workerd.allowance['b'] = allowance(900, 'plan_within_allowance', FREE_LIMIT)
    go_paid_release.reconcile()
    assert workerd.calls == [] and workerd.listed == 2  # still walking: nothing is answered out of order
    for _ in range(3):
        go_paid_release.reconcile()
    assert [call[0] for call in workerd.calls] == ['c', 'a'] and workerd.listed == 4
    state = json.loads(workerd.redis[go_paid_release.REVIEW_STATE])
    assert state == {'next_at': NOW + go_paid_release.REVIEW_EVERY_SECONDS}
    assert workerd.redis[BOOKED] == 240


def test_the_next_review_comes_sooner_only_while_a_release_left_audio_behind(workerd):
    workerd.due = ['a']
    for reply, wait in (
        ({'state': 'processing', 'chunks': 90, 'seconds': 28800.0, 'over_limit': 40}, 7200),
        ({'state': 'capped', 'chunks': 0, 'seconds': 0.0, 'over_limit': 40}, 21600),  # a spent allowance
        ({'state': 'processing', 'chunks': 40, 'seconds': 1200.0, 'over_limit': 0}, 21600),
        ({'state': 'capped', 'chunks': 0, 'seconds': 0.0, 'over_limit': 40, 'already_recorded': 90}, 7200),
    ):
        workerd.redis.clear()
        workerd.reply['a'] = reply
        go_paid_release.reconcile()
        assert json.loads(workerd.redis[go_paid_release.REVIEW_STATE]) == {'next_at': NOW + wait}


def test_an_owner_whose_review_fails_is_asked_again_before_anyone_behind_it(workerd):
    workerd.due, workerd.reply['a'] = ['a', 'b'], GoAdmissionUnavailable('down')
    go_paid_release.reconcile()
    del workerd.reply['a']
    go_paid_release.reconcile()
    assert [call[0] for call in workerd.calls] == ['a', 'a', 'b']
    assert 'next_at' in json.loads(workerd.redis[go_paid_release.REVIEW_STATE])


def test_an_owner_that_keeps_failing_lets_the_rest_through_and_goes_round_again(workerd):
    tries = go_paid_release.REVIEW_TRIES
    workerd.due, workerd.reply['a'] = ['a', 'b'], GoAdmissionUnavailable('down')
    for _ in range(tries):
        go_paid_release.reconcile()
    assert [call[0] for call in workerd.calls] == ['a'] * tries + ['b']
    del workerd.reply['a']
    go_paid_release.reconcile()
    assert workerd.calls[-1][0] == 'a' and 'next_at' in json.loads(workerd.redis[go_paid_release.REVIEW_STATE])


def test_an_owner_that_always_fails_cannot_hold_up_the_next_review(workerd, caplog):
    caplog.set_level(logging.INFO, logger=go_paid_release.__name__)
    workerd.due, workerd.reply['a'] = ['a'], GoAdmissionUnavailable('down')
    asked = 2 * go_paid_release.REVIEW_TRIES  # in a row, then once in each later round
    for _ in range(asked + 3):
        go_paid_release.reconcile()
    assert len(workerd.calls) == asked
    assert '"failed_remaining": 1' in caplog.text


def test_a_walk_that_fails_goes_on_from_the_last_page(workerd, monkeypatch):
    monkeypatch.setattr(go_paid_release, 'REVIEW_LIST_OWNERS', 1)
    workerd.due, listing, asked = ['a', 'b'], go_session.cover_due, []

    def flaky(after, limit):
        asked.append(after)
        if len(asked) == 2:
            raise GoAdmissionUnavailable('down')
        return listing(after, limit)

    monkeypatch.setattr(go_session, 'cover_due', flaky)
    go_paid_release.reconcile()
    go_paid_release.reconcile()
    assert asked == ['', 'a', 'a', 'b'] and [call[0] for call in workerd.calls] == ['a', 'b']


def test_a_page_that_times_out_is_asked_again_for_fewer_owners(workerd, monkeypatch):
    monkeypatch.setattr(go_paid_release, 'REVIEW_LIST_OWNERS', 4)
    workerd.due, listing, asked = list('abcdefg'), go_session.cover_due, []

    def slow(after, limit):
        asked.append((after, limit))
        if after < 'b' and limit > 1:
            raise GoAdmissionUnavailable('timeout')
        return listing(after, limit)

    monkeypatch.setattr(go_session, 'cover_due', slow)
    for _ in range(5):
        go_paid_release.reconcile()
    # Fewer owners after each failure, more again after each page that answers.
    assert asked == [('', 4), ('', 2), ('', 1), ('a', 2), ('a', 1), ('b', 2), ('d', 4)]
    assert [call[0] for call in workerd.calls] == workerd.due


def test_saves_and_the_review_share_one_daily_bound_and_the_review_leaves_saves_their_part(workerd, monkeypatch):
    monkeypatch.setattr(go_paid_release, 'REVIEW_DAILY_SECONDS', 200)
    monkeypatch.setattr(go_paid_release, 'DAILY_SECONDS', 300)
    workerd.rows, workerd.due = [Snapshot('buyer')], ['a', 'b']
    go_paid_release.reconcile()
    assert workerd.calls == [('buyer', 'funded', False), ('a', 'funded', False)]
    workerd.rows, workerd.settled = [Snapshot('next'), Snapshot('last')], []
    go_paid_release.reconcile()
    assert workerd.calls[2:] == [('next', 'funded', False)]
    assert workerd.settled == [('finish', 'next'), ('defer', 'last', go_paid_release.MAX_RETRY_WAIT_SECONDS)]
    workerd.rows = []
    monkeypatch.setattr(go_paid_release, 'time', SimpleNamespace(time=lambda: NOW + DAY))
    go_paid_release.reconcile()
    assert workerd.calls[-1] == ('b', 'funded', False) and workerd.listed == 1


def test_nothing_is_released_while_the_daily_bound_cannot_be_read(workerd):
    workerd.redis_down, workerd.rows, workerd.due = True, [Snapshot('buyer')], ['held']
    assert go_paid_release.reconcile() == 0
    [(kind, uid, wait)] = workerd.settled
    assert workerd.calls == [] and (kind, uid) == ('defer', 'buyer') and wait < 600


def test_a_release_is_booked_before_it_is_asked_and_the_unused_part_given_back(workerd, monkeypatch):
    during = []
    ask = go_session.release_paid_held

    def release(uid, key, **kwargs):
        during.append(workerd.redis[BOOKED])
        workerd.redis_down = uid == 'uncounted'
        return ask(uid, key, **kwargs)

    monkeypatch.setattr(go_session, 'release_paid_held', release)
    workerd.reply['down'] = GoAdmissionUnavailable('down')
    workerd.rows = [Snapshot('down'), Snapshot('buyer')]
    go_paid_release.reconcile()
    assert during == [28800, 28800] and workerd.redis[BOOKED] == 120
    workerd.rows = [Snapshot('uncounted'), Snapshot('next')]  # Redis fails after the release was booked
    go_paid_release.reconcile()
    assert during == [28800, 28800, 28920] and workerd.redis[BOOKED] == 28920


def test_a_review_failure_never_blocks_the_owed_releases(workerd, monkeypatch):
    monkeypatch.setattr(go_session, 'cover_due', lambda *args: (_ for _ in ()).throw(GoAdmissionUnavailable('down')))
    workerd.rows = [Snapshot('owner')]
    assert go_paid_release.reconcile() == 1


def _workerd(monkeypatch, respond):
    seen = []
    monkeypatch.setattr(go_session, 'workerd_endpoint', lambda: ('https://workerd.invalid', 'aud'))
    monkeypatch.setattr(go_session, 'session_edge_key', lambda: 'k' * 32)
    monkeypatch.setattr(go_session, 'fetch_id_token', lambda *args: 'private-token')
    monkeypatch.setattr(go_session.time, 'time', lambda: NOW)

    def handler(request):
        seen.append(request)
        return respond(request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(go_session.httpx, 'stream', client.stream)
    monkeypatch.setattr(go_session.httpx, 'post', client.post)
    return seen


def test_release_paid_held_signs_the_owner_and_reads_the_receipt(monkeypatch):
    reply = {'version': 1, 'state': 'processing', 'chunks': 3, 'seconds': 120.0}
    seen = _workerd(monkeypatch, lambda request: httpx.Response(200, json=reply))
    assert go_session.release_paid_held('owner', 'paid-release:k', timeout=5) == reply
    [request] = seen
    assert request.method == 'POST' and request.url.path == go_session.PAID_RELEASE_PATH
    assert json.loads(request.content) == {'key': 'paid-release:k'}
    subject, proof = request.headers['X-Omi-Session-Owner'].split('.')
    assert subject == base64.urlsafe_b64encode(b'owner').decode().rstrip('=') + f':{int(NOW) + 30}'
    expected = hmac.digest(b'k' * 32, f'POST\n{go_session.PAID_RELEASE_PATH}\n{subject}'.encode(), hashlib.sha256)
    assert proof == base64.urlsafe_b64encode(expected).decode().rstrip('=')
    assert go_session.release_paid_held('owner', 'paid-release:k', timeout=5, dry_run=True) == reply
    assert json.loads(seen[-1].content) == {'key': 'paid-release:k', 'dry_run': True}
    assert 'X-Omi-Allowance' not in request.headers
    go_session.release_paid_held('owner', 'paid-release:k', timeout=5, grant=('funded', '2027-01'))
    claim, signature = seen[-1].headers['X-Omi-Allowance'].split('.')
    signed = f'allowance\nPOST\n{go_session.PAID_RELEASE_PATH}\n{subject}\n{claim}'.encode()
    assert claim == 'funded:2027-01'
    assert signature == base64.urlsafe_b64encode(hmac.digest(b'k' * 32, signed, hashlib.sha256)).decode().rstrip('=')


@pytest.mark.parametrize(
    'status, body, owners',
    [
        (200, {'version': 1, 'owners': [{'uid': 'zz', 'oldest': 5}], 'next': 'zz'}, ([[5.0, 'zz']], 'zz')),
        (200, {'version': 1, 'owners': None, 'next': ''}, ([], '')),
        (200, {'version': 1, 'owners': ['zz']}, None),  # a workerd that lists everyone at once: the review waits
        (200, {'version': 2, 'owners': None, 'next': ''}, None),
        (404, {}, None),  # a workerd without the route: the review waits
        (503, {}, None),
    ],
)
def test_cover_due_lists_owners_under_the_service_identity(monkeypatch, status, body, owners):
    seen = _workerd(monkeypatch, lambda request: httpx.Response(status, json=body))
    if owners is None:
        with pytest.raises(GoAdmissionUnavailable):
            go_session.cover_due('z', 50)
    else:
        assert go_session.cover_due('z', 50) == owners
    [request] = seen
    assert request.url.path == go_session.COVER_DUE_PATH
    assert json.loads(request.content) == {'version': 1, 'after': 'z', 'limit': 50}
    assert request.headers['Authorization'] == 'Bearer private-token'
    assert 'X-Omi-Session-Owner' not in request.headers


@pytest.mark.parametrize(
    'status,body,expected',
    [
        (410, b'', None),  # erased owner: nothing left to release
        (404, b'', GoAdmissionUnavailable),  # a workerd without the route is not done
        (503, b'', GoAdmissionUnavailable),
        (200, b'{"version":1,"state":"released","chunks":0,"seconds":0}', GoAdmissionUnavailable),
        (200, b'{"version":1,"state":"none"}', GoAdmissionUnavailable),
    ],
)
def test_release_paid_held_only_treats_an_answer_as_final(monkeypatch, status, body, expected):
    _workerd(monkeypatch, lambda request: httpx.Response(status, content=body))
    if expected is None:
        assert go_session.release_paid_held('owner', 'paid-release:k', timeout=5) is None
    else:
        with pytest.raises(expected):
            go_session.release_paid_held('owner', 'paid-release:k', timeout=5)


def test_other_workerd_reads_still_treat_404_as_absent(monkeypatch):
    _workerd(monkeypatch, lambda request: httpx.Response(404))
    assert go_session.status('owner', 'bp_go_' + 'a' * 64) is None


def test_failed_defer_retries_the_continuation_without_booking_again(workerd, monkeypatch):
    snapshot = Snapshot('buyer')
    workerd.rows = [snapshot]
    workerd.reply['buyer'] = {'state': 'processing', 'chunks': 3, 'seconds': 120, 'over_limit': 2}

    def defer(row, *, due_at, attempts, key):
        assert row is snapshot and attempts == 0
        saved.append((due_at, key))
        if len(saved) == 1:
            raise TimeoutError

    saved = []
    monkeypatch.setattr(go_paid_release.store, 'defer', defer)
    with pytest.raises(TimeoutError):
        go_paid_release.reconcile()
    workerd.reply['buyer'] = {'state': 'processing', 'chunks': 0, 'seconds': 0}
    monkeypatch.setattr(go_paid_release, 'time', SimpleNamespace(time=lambda: NOW + 60))
    go_paid_release.reconcile()
    assert workerd.redis[BOOKED] == 120
    assert saved == [(NOW + 30, 'next')] * 2
    assert len(workerd.calls) == 1
    snapshot.row['key'] = 'next'
    workerd.reply['buyer'] = {'state': 'capped', 'chunks': 0, 'seconds': 0, 'over_limit': 2}
    go_paid_release.reconcile()
    assert workerd.settled == [('finish', 'buyer')]
    assert workerd.redis[BOOKED] == 120


def test_listing_failure_is_distinct_from_owner_failure_and_resumes(workerd, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=go_paid_release.__name__)
    pages = iter(
        [
            (200, {'version': 1, 'owners': [{'oldest': 2, 'uid': 'private-a'}], 'next': 'private-a'}),
            (503, {'detail': 'private-error'}),
            (200, {'version': 1, 'owners': [{'oldest': 1, 'uid': 'private-b'}], 'next': 'private-b'}),
            (200, {'version': 1, 'owners': None, 'next': ''}),
        ]
    )

    def respond(request):
        status, body = next(pages)
        return httpx.Response(status, json=body)

    seen = _workerd(monkeypatch, respond)
    monkeypatch.setattr(go_session, 'cover_due', cover_due)
    monkeypatch.setattr(go_paid_release, 'REVIEW_LIST_OWNERS', 1)
    go_paid_release.reconcile()
    assert not workerd.calls
    assert 'event=go_cover_list reason=http status=503' in caplog.text and 'resumed=1' in caplog.text
    assert 'event=go_cover_review outcome=unavailable error=GoAdmissionUnavailable' in caplog.text
    assert 'owner_failed' not in caplog.text and 'private-' not in caplog.text
    go_paid_release.reconcile()
    assert [json.loads(req.content)['after'] for req in seen] == ['', 'private-a', 'private-a', 'private-b']
    assert [call[0] for call in workerd.calls] == ['private-b', 'private-a']
    assert 'outcome=complete mode=release' in caplog.text
    assert json.loads(caplog.messages[-1].split('totals=')[1]) == {
        'owners': 2,
        'covered': 2,
        'chunks': 6,
        'seconds': 240,
        'reopened': 2,
        'over_limit': 0,
        'already_recorded': 0,
        'failed_remaining': 0,
    }


@pytest.mark.parametrize(
    'failure, expected',
    [
        ('identity', 'identity'),
        (403, 'forbidden'),
        ('timeout', 'timeout'),
        (200, 'receipt_body'),
    ],
)
def test_listing_diagnostics_never_include_request_or_response_details(monkeypatch, caplog, failure, expected):
    def respond(request):
        if failure == 'timeout':
            raise httpx.ReadTimeout('private-error')
        return httpx.Response(failure, content=b'private-body')

    _workerd(monkeypatch, respond)
    if failure == 'identity':
        monkeypatch.setattr(
            go_session, 'fetch_id_token', lambda *args: (_ for _ in ()).throw(ValueError('private-token'))
        )

    with pytest.raises(GoAdmissionUnavailable) as exc:
        cover_due('private-cursor', 50)
    assert exc.value.reason.value == expected
    assert f'event=go_cover_list reason={expected} ' in caplog.text
    assert 'private-' not in caplog.text


@pytest.mark.parametrize('seconds, wait', [(0, 480), (2400, 600)])
def test_comparison_failed_defer_replays_only_the_write(workerd, monkeypatch, seconds, wait):
    snapshot = Snapshot('buyer', attempts=1)
    workerd.rows = [snapshot]
    workerd.reply['buyer'] = {
        'state': 'processing' if seconds else 'capped',
        'chunks': int(bool(seconds)),
        'seconds': seconds,
        'over_limit': 1,
        'retry_comparison': True,
    }
    writes = []

    def defer(row, *, due_at, attempts, key):
        writes.append((due_at, attempts, key))
        if len(writes) == 1:
            raise TimeoutError

    monkeypatch.setattr(go_paid_release.store, 'defer', defer)
    with pytest.raises(TimeoutError):
        go_paid_release.reconcile()
    monkeypatch.setattr(go_paid_release.time, 'time', lambda: NOW + 60)
    assert go_paid_release.reconcile() == 1
    assert len(workerd.calls) == 1
    assert workerd.redis[BOOKED] == seconds
    assert writes == [(NOW + wait, 2, 'next')] * 2

    snapshot.row.update(key='next', attempts=writes[-1][1])
    monkeypatch.setattr(go_paid_release.time, 'time', lambda: NOW + wait)
    workerd.reply['buyer'] = {'state': 'capped', 'chunks': 0, 'seconds': 0, 'retry_comparison': True}
    assert go_paid_release.reconcile() == 1
    assert writes[-1][:2] == (NOW + wait + 960, 3)


def test_continuation_cache_failure_reports_degraded_and_defers(workerd, monkeypatch):
    workerd.rows = [Snapshot('buyer')]
    workerd.reply['buyer'] = {'state': 'processing', 'chunks': 3, 'seconds': 120, 'over_limit': 1}
    original = workerd.redis.eval

    def fail_marker(script, *args):
        if script == go_paid_release.SETTLE_STEP:
            raise ConnectionError
        return original(script, *args)

    monkeypatch.setattr(workerd.redis, 'eval', fail_marker)
    assert go_paid_release.reconcile() == 1
    assert workerd.fallbacks == ['degraded']
    assert workerd.settled == [('again', 'buyer', 30)]


@pytest.mark.parametrize('comparison', [False, True])
@pytest.mark.parametrize('committed', [False, True])
def test_continuation_and_firestore_failure_charge_the_step_once(workerd, monkeypatch, comparison, committed):
    snapshot = Snapshot('buyer', attempts=1)
    workerd.rows = [snapshot]
    workerd.reply['buyer'] = {
        'state': 'processing',
        'chunks': 3,
        'seconds': 120,
        'over_limit': 1,
        'retry_comparison': comparison,
    }
    writes = []
    original = workerd.redis.eval
    failed = False

    def fail_marker(script, *args):
        nonlocal failed
        if script == go_paid_release.SETTLE_STEP and not failed:
            failed = True
            if committed:
                original(script, *args)
            raise ConnectionError
        return original(script, *args)

    def defer(row, *, due_at, attempts, key):
        writes.append((due_at, attempts, key))
        if len(writes) == 1:
            raise TimeoutError

    monkeypatch.setattr(workerd.redis, 'eval', fail_marker)
    monkeypatch.setattr(go_paid_release.store, 'defer', defer)
    with pytest.raises(TimeoutError):
        go_paid_release.reconcile()
    assert failed and workerd.fallbacks == ['degraded']
    assert workerd.redis[BOOKED] == 120
    workerd.reply['buyer'] = {'state': 'processing', 'chunks': 0, 'seconds': 0}
    monkeypatch.setattr(go_paid_release.time, 'time', lambda: NOW + (DAY if comparison else 60))
    assert go_paid_release.reconcile() == 1
    assert workerd.redis[BOOKED] == 120
    assert len(workerd.calls) == 1
    assert writes == ([(NOW + 480, 2, 'next')] if comparison else [(NOW + 30, 0, 'next')]) * 2


@pytest.mark.parametrize('elapsed', [0, DAY])
def test_unsettled_booking_survives_redis_outage_and_failed_defer(workerd, monkeypatch, elapsed):
    workerd.rows = [Snapshot('buyer')]
    workerd.reply['buyer'] = {'state': 'processing', 'chunks': 3, 'seconds': 120, 'over_limit': 1}
    original = workerd.redis.eval
    defer = go_paid_release.store.defer

    def outage(script, *args):
        if script == go_paid_release.SETTLE_STEP:
            raise ConnectionError
        return original(script, *args)

    def fail_defer(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(workerd.redis, 'eval', outage)
    monkeypatch.setattr(go_paid_release.store, 'defer', fail_defer)
    with pytest.raises(TimeoutError):
        go_paid_release.reconcile()
    assert workerd.redis[BOOKED] == go_paid_release.CALL_SECONDS
    monkeypatch.setattr(workerd.redis, 'eval', original)
    monkeypatch.setattr(go_paid_release.store, 'defer', defer)
    workerd.reply['buyer'] = {'state': 'processing', 'chunks': 0, 'seconds': 0}
    tomorrow = f'go_cover_released:{int(NOW // DAY) + 1}'
    workerd.redis[tomorrow] = go_paid_release.DAILY_SECONDS - 120
    monkeypatch.setattr(go_paid_release.time, 'time', lambda: NOW + elapsed)
    during = []
    release = go_session.release_paid_held

    def observe(*args, **kwargs):
        during.append(workerd.redis[BOOKED] + workerd.redis[tomorrow])
        return release(*args, **kwargs)

    monkeypatch.setattr(go_session, 'release_paid_held', observe)
    assert go_paid_release.reconcile() == 1
    assert during == [go_paid_release.DAILY_SECONDS - 120 + go_paid_release.CALL_SECONDS]
    assert workerd.redis[BOOKED] == go_paid_release.CALL_SECONDS
    assert workerd.redis[tomorrow] == go_paid_release.DAILY_SECONDS - 120
    assert workerd.settled == [('again', 'buyer', elapsed + 7200)]
    if elapsed:
        workerd.rows = [Snapshot('new'), Snapshot('blocked')]
        assert go_paid_release.reconcile() == 1
        assert workerd.redis[tomorrow] == go_paid_release.DAILY_SECONDS
        assert [call[0] for call in workerd.calls] == ['buyer', 'buyer', 'new']
        assert workerd.settled[-1][:2] == ('defer', 'blocked')


def test_pending_step_first_processed_after_midnight_uses_todays_cap(workerd, monkeypatch):
    workerd.rows = [Snapshot('buyer', attempts=1)]
    workerd.redis[BOOKED] = go_paid_release.CALL_SECONDS
    workerd.redis['go_cover_continue:cover-release:buyer'] = BOOKED
    today = f'go_cover_released:{int(NOW // DAY) + 1}'
    monkeypatch.setattr(go_paid_release.time, 'time', lambda: NOW + DAY)
    workerd.redis[today] = go_paid_release.DAILY_SECONDS
    assert go_paid_release.reconcile() == 0
    assert not workerd.calls
    assert workerd.redis[BOOKED] == go_paid_release.CALL_SECONDS
    workerd.redis[today] = go_paid_release.DAILY_SECONDS - 120
    workerd.reply['buyer'] = {'state': 'processing', 'chunks': 3, 'seconds': 120, 'retry_comparison': True}
    assert go_paid_release.reconcile() == 1
    assert workerd.redis[BOOKED] == 0
    assert workerd.redis[today] == go_paid_release.DAILY_SECONDS
    assert workerd.settled[-1] == ('again', 'buyer', DAY + 480)


def test_lost_go_answer_is_counted_in_full_once_on_retry(workerd):
    workerd.rows = [Snapshot('buyer')]
    workerd.reply['buyer'] = GoAdmissionUnavailable('lost')
    assert go_paid_release.reconcile() == 0
    assert workerd.redis[BOOKED] == 0
    workerd.reply['buyer'] = {'state': 'processing', 'chunks': 0, 'seconds': 0}
    assert go_paid_release.reconcile() == 1
    assert go_paid_release.reconcile() == 1
    assert workerd.redis[BOOKED] == go_paid_release.CALL_SECONDS
    assert len(workerd.calls) == 2
    assert workerd.settled[-2:] == [('again', 'buyer', 7200)] * 2


def test_review_failed_progress_save_resumes_each_owner_once(workerd, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=go_paid_release.__name__)
    monkeypatch.setattr(go_paid_release, 'REVIEW_PAGE', 2)
    workerd.due = ['c', 'a', 'b']
    workerd.reply['c'] = {'state': 'processing', 'chunks': 2, 'seconds': 120, 'over_limit': 1}
    original = workerd.redis.set
    failed = False

    def fail_after_release(name, *args, **kwargs):
        nonlocal failed
        if name == go_paid_release.REVIEW_STATE and workerd.calls and not failed:
            failed = True
            raise ConnectionError
        return original(name, *args, **kwargs)

    monkeypatch.setattr(workerd.redis, 'set', fail_after_release)
    go_paid_release.reconcile()
    assert failed and workerd.redis[BOOKED] == 240
    workerd.reply['c'] = workerd.reply['a'] = {'state': 'processing', 'chunks': 0, 'seconds': 0}
    monkeypatch.setattr(go_paid_release.time, 'time', lambda: NOW + 60)
    go_paid_release.reconcile()
    assert workerd.redis[BOOKED] == 240
    state = json.loads(workerd.redis[go_paid_release.REVIEW_STATE])
    assert state['owners'] == ['b'] and state['started'] == NOW and state['partial']
    assert state['totals']['chunks'] == 5 and state['totals']['seconds'] == 240
    go_paid_release.reconcile()
    assert [call[0] for call in workerd.calls] == ['c', 'a', 'b']
    assert workerd.redis[BOOKED] == 360
    assert json.loads(workerd.redis[go_paid_release.REVIEW_STATE]) == {'next_at': NOW + 60 + 7200}
    assert '"owners": 3' in caplog.text and '"seconds": 360' in caplog.text


def test_review_failed_completion_at_cap_only_reports_after_save(workerd, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=go_paid_release.__name__)
    monkeypatch.setattr(go_paid_release, 'REVIEW_DAILY_SECONDS', 120)
    workerd.due = ['a']
    original = workerd.redis.set

    def fail_completion(name, value, **kwargs):
        if name == go_paid_release.REVIEW_STATE and 'next_at' in json.loads(value):
            raise ConnectionError
        return original(name, value, **kwargs)

    monkeypatch.setattr(workerd.redis, 'set', fail_completion)
    go_paid_release.reconcile()
    assert 'outcome=complete' not in caplog.text
    assert workerd.redis[BOOKED] == 120
    monkeypatch.setattr(workerd.redis, 'set', original)
    workerd.allowance['a'] = allowance(900, 'plan_within_allowance', FREE_LIMIT)
    go_paid_release.reconcile()
    assert len(workerd.calls) == 1 and workerd.redis[BOOKED] == 120
    assert caplog.text.count('outcome=complete mode=release') == 1 and '"seconds": 120' in caplog.text
