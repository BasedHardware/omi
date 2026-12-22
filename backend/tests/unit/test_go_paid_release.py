"""F6: a newly paid owner's parked Go chunks are released through workerd, never at billing's expense."""

import hashlib
import hmac
import base64
import json
import time
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from database import go_paid_release as store
from models.users import PlanType, Subscription, SubscriptionStatus
from scripts import go_paid_release_backfill as backfill
from utils.batch_pipeline import go_paid_release, go_session
from utils.batch_pipeline.go_transport import AdmissionFailure, GoAdmissionUnavailable

NOW = 1_800_000_000.0
DAY = 24 * 3600


def sub(plan, *, end=NOW + 7 * DAY, status=SubscriptionStatus.active):
    return Subscription(plan=plan, status=status, current_period_end=end)


FREE = sub(PlanType.basic, end=None)
PAID = sub(PlanType.unlimited_v2)
LAPSED = sub(PlanType.unlimited_v2, end=NOW - 1)


@pytest.mark.parametrize(
    'previous,current,expected',
    [
        (FREE, PAID, True),  # purchase, or a trial: workerd sees the stored plan, not the Stripe status
        (None, PAID, True),
        (LAPSED, PAID, True),  # resubscribe after the period ended
        (PAID, sub(PlanType.unlimited_v2, end=NOW + 30 * DAY), False),  # renewal or trial conversion
        (FREE, FREE, False),
        (FREE, LAPSED, False),
        (PAID, FREE, False),
    ],
)
def test_became_paid_follows_workerd_plan_reader(previous, current, expected):
    assert go_paid_release.became_paid(previous, current, NOW) is expected


class Seams:
    """Every seam go_paid_release reaches, wired once; tests change behavior, not the wiring."""

    def __init__(self):
        self.configured = True
        self.arm_fails = self.submit_fails = self.run_queued = False
        self.reply = None  # workerd's answer: a dict, None (erased), an exception, or a function of uid
        self.due_rows = []
        self.calls, self.queued, self.workerd, self.fallbacks = [], [], [], []

    def arm(self, uid, key, *, now, due_at):
        self.calls.append(('arm', uid, key, due_at - now))
        if self.arm_fails:
            raise RuntimeError('firestore down')

    def settle(self, uid, key):
        self.calls.append(('settle', uid, key))

    def due(self, now, limit):
        return list(self.due_rows)

    def finish(self, snapshot):
        self.calls.append(('finish', snapshot.row['uid']))

    def defer(self, snapshot, *, due_at, attempts):
        self.calls.append(('defer', snapshot.row['uid'], due_at - NOW, attempts))

    def submit(self, executor, fn, *args):
        if self.submit_fails:
            raise RuntimeError('executor shut down')
        self.queued.append(args)
        attempt = Future()
        if self.run_queued:
            attempt.set_result(fn(*args))
        return attempt

    def release(self, uid, key, *, timeout, dry_run=False):
        self.workerd.append((uid, key, timeout, 'dry_run') if dry_run else (uid, key, timeout))
        reply = self.reply(uid) if callable(self.reply) else self.reply
        if isinstance(reply, Exception):
            raise reply
        return reply

    def outcomes(self, *fields):
        return [tuple(f[name] for name in fields) for f in self.fallbacks]


@pytest.fixture
def seams(monkeypatch):
    fake = Seams()
    monkeypatch.setattr(go_paid_release, 'store', fake)
    monkeypatch.setattr(go_paid_release.time, 'time', lambda: NOW)
    monkeypatch.setattr(go_paid_release, 'session_log_configured', lambda: fake.configured)
    monkeypatch.setattr(go_paid_release, 'submit_with_context', fake.submit)
    fake.parked_settles = []
    monkeypatch.setattr(go_paid_release, '_queue_parked_settle', fake.parked_settles.append)
    monkeypatch.setattr(go_paid_release, 'record_fallback', lambda **kwargs: fake.fallbacks.append(kwargs))
    monkeypatch.setattr(go_paid_release.go_session, 'release_paid_held', fake.release)
    return fake


def test_after_paid_save_arms_then_queues_only_a_new_payment_and_never_raises(seams):
    go_paid_release.after_paid_save('owner', 'checkout:cs_1', FREE, PAID)
    assert go_paid_release.after_paid_save('owner', 'subscription:evt_2', PAID, PAID) is None
    assert seams.calls == [('arm', 'owner', 'paid-release:checkout:cs_1', go_paid_release.RETRY_AFTER_SECONDS)]
    assert seams.queued == [('owner', 'paid-release:checkout:cs_1', True)]
    assert seams.parked_settles == ['owner']  # Python's parked uploads, for the new payment only (SCA-6641).

    seams.configured = False
    go_paid_release.after_paid_save('owner', 'checkout:cs_3', FREE, PAID)
    assert len(seams.calls) == 1 and len(seams.queued) == 1

    # No intent recorded: the attempt still runs, and says so if it fails.
    seams.configured, seams.arm_fails = True, True
    go_paid_release.after_paid_save('owner', 'checkout:cs_4', FREE, PAID)
    assert seams.queued[-1] == ('owner', 'paid-release:checkout:cs_4', False)

    seams.arm_fails, seams.submit_fails = False, True
    go_paid_release.after_paid_save('owner', 'checkout:cs_5', FREE, PAID)
    assert seams.outcomes('to_mode', 'reason', 'outcome') == [('reconcile', 'enqueue_failed', 'degraded')]


def test_release_key_is_bounded():
    assert go_paid_release.release_key('checkout:cs_1') == 'paid-release:checkout:cs_1'
    assert len(go_paid_release.release_key('x' * 400)) == len('paid-release:') + 64


def test_first_attempt_settles_the_intent_once_workerd_answers(seams):
    seams.reply = {'version': 1, 'state': 'processing', 'chunks': 27, 'seconds': 1100.0}
    assert go_paid_release.first_attempt('owner', 'paid-release:checkout:cs_1', True) == (None, seams.reply)
    assert seams.workerd == [('owner', 'paid-release:checkout:cs_1', go_paid_release.INLINE_TIMEOUT_SECONDS)]
    assert seams.calls == [('settle', 'owner', 'paid-release:checkout:cs_1')]
    assert seams.fallbacks == []


def test_first_attempt_leaves_a_failed_call_to_the_reconciler(seams):
    seams.reply = GoAdmissionUnavailable('down', reason=AdmissionFailure.TIMEOUT)
    assert go_paid_release.first_attempt('owner', 'paid-release:checkout:cs_1', True) == ('timeout', None)
    assert seams.calls == []
    assert seams.outcomes('to_mode', 'reason', 'outcome') == [('reconcile', 'timeout', 'degraded')]


def test_first_attempt_without_an_intent_is_the_only_try(seams):
    seams.reply = GoAdmissionUnavailable('down')
    go_paid_release.first_attempt('owner', 'paid-release:checkout:cs_1', False)
    assert len(seams.workerd) == 1
    assert seams.outcomes('to_mode', 'outcome') == [('none', 'exhausted')]
    seams.reply = None  # erased owner: an answer, nothing to settle
    go_paid_release.first_attempt('owner', 'paid-release:checkout:cs_1', False)
    assert len(seams.workerd) == 2 and len(seams.fallbacks) == 1 and seams.calls == []


class Snapshot:
    def __init__(self, uid, key, armed_at, attempts=0):
        self.row = {'uid': uid, 'key': key, 'armed_at': armed_at, 'attempts': attempts}

    def to_dict(self):
        return dict(self.row)


def test_reconcile_retries_with_backoff_and_gives_up_after_the_park_window(seams):
    armed = datetime.fromtimestamp(NOW - 600, tz=timezone.utc)
    seams.due_rows = [
        Snapshot('a', 'paid-release:a', armed),
        Snapshot('b', 'paid-release:b', armed, attempts=2),
        Snapshot('c', 'paid-release:c', armed - timedelta(days=7)),
        Snapshot('d', 'paid-release:d', armed),  # deleted or erased: workerd answers 410
    ]
    replies = {'b': GoAdmissionUnavailable('down'), 'd': None}
    seams.reply = lambda uid: replies.get(uid, {'version': 1, 'state': 'none', 'chunks': 0, 'seconds': 0})

    assert go_paid_release.reconcile(limit=5) == 2
    assert seams.calls == [('finish', 'a'), ('defer', 'b', 960, 3), ('finish', 'c'), ('finish', 'd')]
    assert seams.outcomes('outcome') == [('recovered',), ('exhausted',), ('recovered',)]

    seams.configured = False
    assert go_paid_release.reconcile() == 0
    assert len(seams.workerd) == 3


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


class FakeDoc:
    def __init__(self, docs, doc_id):
        self.docs, self.id = docs, doc_id

    def create(self, data, **kwargs):
        from google.api_core.exceptions import AlreadyExists

        if self.id in self.docs:
            raise AlreadyExists('exists')
        self.docs[self.id] = data

    def delete(self, **kwargs):
        self.docs.pop(self.id, None)


def test_arm_keeps_the_first_intent_for_a_key():
    docs = {}
    client = SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda doc_id: FakeDoc(docs, doc_id)))
    store.arm('owner', 'paid-release:k', now=NOW, due_at=NOW + 120, firestore_client=client)
    store.arm('owner', 'paid-release:k', now=NOW + 60, due_at=NOW + 180, firestore_client=client)
    [(doc_id, row)] = docs.items()
    assert doc_id == store.intent_id('owner', 'paid-release:k') != store.intent_id('other', 'paid-release:k')
    assert row['armed_at'] == datetime.fromtimestamp(NOW, tz=timezone.utc) and row['attempts'] == 0
    store.settle('owner', 'paid-release:k', firestore_client=client)
    assert docs == {}


PROCESSING = {'version': 1, 'state': 'processing', 'chunks': 3, 'seconds': 120.0}


@pytest.fixture
def backfill_run(seams, monkeypatch, capsys):
    """Runs the backfill CLI against the seams; owners are named by their plan."""
    plans = {'paid': PAID, 'also-paid': PAID, 'free': FREE}
    monkeypatch.setattr(backfill.users_db, 'get_existing_user_subscription', plans.get)
    monkeypatch.setattr(backfill, 'session_log_configured', lambda: seams.configured)

    def run(*argv):
        code = backfill.main(list(argv))
        return code, [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    return run


def test_backfill_dry_run_asks_workerd_and_writes_nothing(seams, backfill_run):
    seams.reply = PROCESSING
    code, lines = backfill_run('--uid', 'paid', '--uid', 'free', '--uid', 'paid', '--uid', 'nobody')
    assert code == 1
    assert [(line['uid'], line['outcome']) for line in lines] == [
        ('paid', 'would_release'),
        ('free', 'refused_not_paid'),
        ('nobody', 'refused_not_paid'),
    ]
    assert lines[0]['key'] == 'paid-release:backfill:paid'
    assert (lines[0]['chunks'], lines[0]['seconds'], lines[0]['paced_seconds']) == (3, 120.0, 30.0)
    assert seams.workerd == [('paid', 'paid-release:backfill:paid', 5, 'dry_run')]
    assert seams.calls == [] and seams.queued == []


def test_backfill_apply_takes_the_webhook_path(seams, backfill_run):
    seams.run_queued, seams.reply = True, PROCESSING
    code, [line] = backfill_run('--uid', 'paid', '--apply')
    assert code == 0 and (line['outcome'], line['chunks']) == ('released', 3)
    key = 'paid-release:backfill:paid'
    assert seams.calls == [('arm', 'paid', key, go_paid_release.RETRY_AFTER_SECONDS), ('settle', 'paid', key)]
    assert seams.workerd == [('paid', key, go_paid_release.INLINE_TIMEOUT_SECONDS)]

    # A failed call leaves the armed intent to the reconciler; workerd's own paid check still refuses.
    seams.calls.clear()
    seams.reply = GoAdmissionUnavailable('down')
    code, [line] = backfill_run('--uid', 'paid', '--apply')
    assert code == 1 and (line['outcome'], line['retry']) == ('unavailable', 'reconciler')
    assert seams.calls == [('arm', 'paid', key, go_paid_release.RETRY_AFTER_SECONDS)]
    seams.reply = {'version': 1, 'state': 'unpaid', 'chunks': 0, 'seconds': 0}
    code, [line] = backfill_run('--uid', 'paid', '--apply')
    assert code == 1 and line['outcome'] == 'refused_not_paid_by_workerd'


def test_backfill_refuses_without_workerd_or_a_valid_uid(seams, backfill_run):
    seams.configured = False
    assert backfill_run('--uid', 'paid', '--apply') == (1, [{'outcome': 'refused_workerd_not_configured'}])
    seams.configured = True
    code, [line] = backfill_run('--uid', 'users/paid')
    assert code == 1 and line['outcome'] == 'refused_invalid_uid'
    assert seams.workerd == [] and seams.calls == []


def test_backfill_apply_waits_out_each_owner_before_the_next(seams, backfill_run, monkeypatch):
    waits = []
    monkeypatch.setattr(backfill, 'time', SimpleNamespace(time=time.time, sleep=waits.append))
    seams.run_queued, seams.reply = True, PROCESSING
    code, lines = backfill_run('--uid', 'paid', '--uid', 'also-paid', '--apply')
    assert code == 0 and [line['outcome'] for line in lines] == ['released', 'released']
    assert waits == [30.0]  # 120 s released at 4 s per second, and none after the last owner
