"""Go-held audio of a covered owner is released: asked for in the plan's own commit, retried, and reviewed before expiry."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from types import SimpleNamespace

import httpx
import pytest

from database import go_paid_release as store
from database import users as users_db
from models.users import PlanType, Subscription, SubscriptionStatus
from utils import subscription as subscription_utils
from utils.batch_pipeline import go_paid_release, go_session
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.subscription import TranscriptionAllowance

NOW = 1_800_000_000.0
DAY = 24 * 3600
FREE = {'plan': 'basic', 'status': 'active', 'current_period_end': None}


def paid(end=NOW + 7 * DAY, plan=PlanType.unlimited_v2):
    return Subscription(plan=plan, status=SubscriptionStatus.active, current_period_end=int(end))


class Account:
    """One users document and its intents, with commits that land together or not at all."""

    def __init__(self, monkeypatch, subscription):
        self.user = {'subscription': subscription}
        self.intents = []
        self.before_commit = None
        monkeypatch.setattr(users_db, 'db', self)
        monkeypatch.setattr(users_db, 'invalidate_subscription', lambda uid: None)
        monkeypatch.setattr(users_db, 'run_transactional', self.run)

    def collection(self, name):
        return SimpleNamespace(document=lambda doc_id: SimpleNamespace(name=name, get=self.read))

    def read(self, field_paths=None, transaction=None):
        return SimpleNamespace(exists=True, to_dict=lambda: dict(self.user))

    def run(self, client, body, **kwargs):
        while True:
            writes, seen = [], dict(self.user)
            tx = SimpleNamespace(
                update=lambda ref, data: writes.append((ref.name, data)),
                set=lambda ref, data: writes.append((ref.name, data)),
            )
            result = body.to_wrap(tx)
            hook, self.before_commit = self.before_commit, None
            if hook:
                hook()
            if self.user != seen:
                continue  # Firestore aborts and replays a transaction whose read changed
            for name, data in writes:
                self.user.update(data) if name == 'users' else self.intents.append(data)
            return result


@pytest.fixture
def account(monkeypatch):
    return Account(monkeypatch, dict(FREE))


def webhook(account):
    users_db.update_user_subscription('owner', paid().model_dump())


def refresh(account):
    subscription_utils._persist_reconciled_subscription('owner', paid())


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
        allowance={}, calls=[], reply={}, rows=[], settled=[], due=[], redis={}, enabled=True, plans={}, fallbacks=[]
    )

    def release(uid, key, *, timeout, dry_run=False, grant=None):
        fake.calls.append((uid, grant and grant[0], dry_run))
        reply = fake.reply.get(uid, {'state': 'processing', 'chunks': 3, 'seconds': 120.0, 'held': 2, 'reopened': 1})
        if isinstance(reply, Exception):
            raise reply
        return reply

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
    monkeypatch.setattr(go_paid_release.users_db, 'get_user_valid_subscription', lambda uid, **kw: fake.plans.get(uid))
    monkeypatch.setattr(go_session, 'release_paid_held', release)
    monkeypatch.setattr(go_session, 'cover_due', lambda after, limit: [uid for uid in fake.due if uid > after][:limit])
    monkeypatch.setattr(
        go_paid_release.redis_db,
        'r',
        SimpleNamespace(
            get=fake.redis.get,
            set=lambda key, value, ex: fake.redis.update({key: value}),
            incrby=lambda key, n: fake.redis.update({key: fake.redis.get(key, 0) + n}),
            expire=lambda key, seconds: None,
        ),
    )
    return fake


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
    workerd.reply['owner'] = {'state': 'capped', 'chunks': 0, 'seconds': 0.0, 'over_limit': 40}  # a spent allowance
    assert go_paid_release.reconcile() == 1
    assert workerd.settled == [('again', 'owner', 7200.0), ('finish', 'owner')]


def test_an_intent_older_than_the_hold_is_given_up_loudly(workerd):
    workerd.rows = [Snapshot('late', age=7 * DAY)]
    assert go_paid_release.reconcile() == 0
    assert workerd.settled == [('finish', 'late')] and workerd.fallbacks == ['exhausted']


def test_the_switch_off_keeps_workerds_own_plan_read_and_makes_the_review_a_dry_run(workerd):
    workerd.enabled, workerd.rows, workerd.due = False, [Snapshot('buyer')], ['held']
    go_paid_release.reconcile()
    assert workerd.calls == [('buyer', None, False), ('held', 'funded', True)]


def test_the_review_pages_every_owner_then_rests(workerd, monkeypatch):
    monkeypatch.setattr(go_paid_release, 'REVIEW_PAGE', 2)
    workerd.due = ['a', 'b', 'c']
    workerd.allowance['b'] = allowance(900, 'plan_within_allowance', FREE_LIMIT)
    workerd.reply['a'] = GoAdmissionUnavailable('down')
    for _ in range(4):
        go_paid_release.reconcile()
    assert [call[0] for call in workerd.calls] == ['a', 'c']
    state = json.loads(workerd.redis[go_paid_release.REVIEW_STATE])
    assert state['next_at'] == NOW + go_paid_release.REVIEW_EVERY_SECONDS
    assert workerd.redis[go_paid_release._released_key(NOW)] == 120


def test_saves_and_the_review_share_one_daily_bound_and_fail_nothing(workerd, monkeypatch):
    monkeypatch.setattr(go_paid_release, 'DAILY_SECONDS', 200)
    workerd.rows, workerd.due = [Snapshot('buyer')], ['a', 'b']
    go_paid_release.reconcile()
    assert workerd.calls == [('buyer', 'funded', False), ('a', 'funded', False), ('b', 'funded', True)]
    workerd.rows, workerd.settled = [Snapshot('next')], []
    go_paid_release.reconcile()
    assert workerd.settled == [('defer', 'next', go_paid_release.MAX_RETRY_WAIT_SECONDS)]


def test_a_staged_run_releases_only_the_named_group(workerd, monkeypatch):
    monkeypatch.setenv(go_paid_release.GROUPS_ENV, 'prepaid')
    workerd.due = ['billed', 'granted', 'prepaid']
    workerd.plans = {
        'billed': SimpleNamespace(stripe_subscription_id='sub_1'),
        'prepaid': SimpleNamespace(prepaid=True, stripe_subscription_id='sub_2'),
        'granted': SimpleNamespace(stripe_subscription_id=None),
    }
    go_paid_release.reconcile()
    assert workerd.calls == [('billed', 'funded', True), ('granted', 'funded', True), ('prepaid', 'funded', False)]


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
