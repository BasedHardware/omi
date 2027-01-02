"""Exercise Waiting Room entry, suppression, assignment and dispatch with an isolated account store."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import waiting_room as db
from routers import waiting_room as visits
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import experiments, omi_flags
from utils.email import lifecycle, waiting_room as mail

NOW = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
ENTERED = NOW - timedelta(hours=24)
TREATMENT = next(str(i) for i in range(100) if mail.arm(str(i)) == 'treatment')
CONTROL = next(str(i) for i in range(100) if mail.arm(str(i)) == 'control')


@pytest.fixture
def client(monkeypatch):
    rule = omi_flags.FlagRule(mail.FLAG, active=True, rollout_percentage=100, surfaces=('backend',))
    monkeypatch.setattr(omi_flags, 'snapshot', Mock(return_value=omi_flags.Snapshot(1, {mail.FLAG: rule})))
    monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', Mock(return_value=0))
    monkeypatch.setattr(experiments, 'emit_product_event', Mock())
    monkeypatch.setattr(mail, 'Facts', Mock(return_value=SimpleNamespace(owner=False)))
    account = SimpleNamespace(
        email='Buyer+Test@Example.com',
        email_verified=True,
        disabled=False,
        user_metadata=SimpleNamespace(creation_timestamp=ENTERED.timestamp() * 1000),
    )
    monkeypatch.setattr(mail.auth, 'get_user', Mock(return_value=account))
    monkeypatch.setattr(mail, '_subscribed', Mock(return_value=True))
    monkeypatch.setattr(mail, '_confirmed_nonbuyer', Mock(return_value=True))
    monkeypatch.setenv('BASE_API_URL', 'https://api.example.com/')
    monkeypatch.setenv('LIFECYCLE_EMAIL_SIGNING_SECRET', 'test-only')
    monkeypatch.setattr(lifecycle, 'send_lifecycle_email', Mock())
    return StrictFirestore(
        {
            ('users', uid): {'waiting_room_entered_at': ENTERED, 'waiting_room_due_at': NOW}
            for uid in (TREATMENT, CONTROL)
        }
    )


def test_authenticated_post_first_entry_and_sticky_owner(client, monkeypatch):
    monkeypatch.setattr(db, 'get_firestore_client', lambda: client)
    app = FastAPI()
    app.include_router(visits.router)
    app.dependency_overrides[visits.auth.get_current_user_uid] = lambda: 'self'
    api = TestClient(app)

    def visit(action):
        return api.post('/v1/users/waiting-room', json={'action': action, 'uid': 'other'})

    assert visit('entered').json()['status'] == 'ok'
    user = client.rows['users', 'self']
    first = user['waiting_room_entered_at']
    assert user['waiting_room_due_at'] == first + timedelta(hours=24)
    assert visit('ordered').status_code == 200
    assert visit('entered').status_code == 200
    assert visit('clear_owner').status_code == 422
    assert client.rows['users', 'self']['waiting_room_entered_at'] == first
    assert client.rows['users', 'self']['waiting_room_owner'] == 'ordered'
    assert ('users', 'other') not in client.rows


def test_out_of_order_and_dark_entry_never_enroll(client):
    db.record_visit('owner', 'have_omi', enroll=False, firestore_client=client)
    db.record_visit('dark', 'entered', enroll=False, firestore_client=client)
    for uid in ('owner', 'dark'):
        db.record_visit(uid, 'entered', enroll=True, firestore_client=client)
        assert 'waiting_room_due_at' not in client.rows['users', uid]


def test_off_or_stale_skips_selection(client, monkeypatch):
    monkeypatch.setattr(mail, 'due_accounts', Mock())
    omi_flags.snapshot_age_seconds.return_value = float('inf')
    mail.run_waiting_room_email()
    omi_flags.snapshot_age_seconds.return_value = 0
    omi_flags.snapshot.return_value = omi_flags.EMPTY
    mail.run_waiting_room_email()
    mail.due_accounts.assert_not_called()
    assert mail.dispatch(TREATMENT, NOW, firestore_client=client) == 'disabled'
    lifecycle.send_lifecycle_email.assert_not_called()


@pytest.mark.parametrize('seconds', [-1, 3600])
def test_recheck_send_window(client, seconds):
    assert mail.dispatch(TREATMENT, NOW + timedelta(seconds=seconds), firestore_client=client) == 'not_due'
    lifecycle.send_lifecycle_email.assert_not_called()


@pytest.mark.parametrize(
    'fields,reason',
    [
        ({'has_paired_device': True}, 'paired'),
        ({'paired_pendants': {'device': {}}}, 'paired'),
        ({'first_device_paired_at': NOW}, 'paired'),
        ({'first_pairing_seen_at': NOW}, 'paired'),
        ({'waiting_room_owner': 'ordered'}, 'owner'),
        ({'waiting_room_owner': 'have_omi'}, 'owner'),
        ({'onboarding': {'device_onboarding_completed': True}}, 'onboarded'),
        ({'email_preferences': {'lifecycle_opted_out': True}}, 'opted_out'),
    ],
)
def test_local_suppressions_before_provider_access(client, fields, reason):
    client.rows['users', TREATMENT].update(fields)
    assert mail.dispatch(TREATMENT, NOW, firestore_client=client) == reason
    mail._subscribed.assert_not_called()
    lifecycle.send_lifecycle_email.assert_not_called()


@pytest.mark.parametrize('reason', ['not_new', 'unverified', 'paired', 'no_consent', 'buyer_or_unknown', 'owner'])
def test_live_suppressions(client, reason):
    account = mail.auth.get_user.return_value
    if reason == 'not_new':
        account.user_metadata.creation_timestamp -= 86400000
    if reason == 'unverified':
        account.email_verified = False
    if reason == 'paired':
        mail.Facts.return_value.owner = True
    if reason == 'no_consent':
        mail._subscribed.return_value = False
    if reason == 'buyer_or_unknown':
        mail._confirmed_nonbuyer.return_value = False
    if reason == 'owner':

        def order_during_lookup(email):
            db.record_visit(TREATMENT, 'ordered', enroll=False, firestore_client=client)
            return True

        mail._confirmed_nonbuyer.side_effect = order_during_lookup
    assert mail.dispatch(TREATMENT, NOW, firestore_client=client) == reason
    lifecycle.send_lifecycle_email.assert_not_called()


@pytest.mark.parametrize('final_consent', [False, TimeoutError()])
def test_consent_lost_after_shopify_never_claims_or_sends(client, monkeypatch, final_consent):
    def lookup(email):
        mail._subscribed.side_effect = [final_consent]
        return True

    mail._confirmed_nonbuyer.side_effect = lookup
    monkeypatch.setattr(lifecycle, 'claim_lifecycle_send', Mock())
    if isinstance(final_consent, Exception):
        with pytest.raises(TimeoutError):
            mail.dispatch(TREATMENT, NOW, firestore_client=client)
    else:
        assert mail.dispatch(TREATMENT, NOW, firestore_client=client) == 'no_consent'
    assert mail._subscribed.call_count == 2
    lifecycle.claim_lifecycle_send.assert_not_called()
    lifecycle.send_lifecycle_email.assert_not_called()


def test_stable_twenty_percent_holdout_and_both_arms_persisted(client):
    draws = [mail.arm(str(i)) for i in range(10000)]
    assert draws == [mail.arm(str(i)) for i in range(10000)]
    assert 1850 < draws.count('control') < 2150
    assert mail.dispatch(CONTROL, NOW, firestore_client=client) == 'holdout'
    lifecycle.send_lifecycle_email.assert_not_called()
    assert mail.dispatch(TREATMENT, NOW, firestore_client=client) == 'sent'
    for uid in (CONTROL, TREATMENT):
        assert client.rows['experiments', mail.CAMPAIGN, 'assignments', uid]['variant'] == mail.arm(uid)
        assert mail.dispatch(uid, NOW, firestore_client=client) == 'not_due'
    lifecycle.send_lifecycle_email.assert_called_once()
    assert lifecycle.send_lifecycle_email.call_args.kwargs['to_email'] == 'buyer+test@example.com'
    assert not lifecycle.claim_lifecycle_send(TREATMENT, mail.CAMPAIGN, firestore_client=client)


def test_lookup_failure_or_ambiguous_send_never_retries(client, monkeypatch):
    monkeypatch.setattr(mail, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(mail, 'due_accounts', lambda *a, **kw: [CONTROL, TREATMENT])
    monkeypatch.setattr(mail.mass_sends, 'skips', lambda: lambda uid: False)
    monkeypatch.setattr(mail, 'datetime', Mock(wraps=datetime, now=lambda tz: NOW))
    mail._confirmed_nonbuyer.side_effect = [TimeoutError(), True]
    lifecycle.send_lifecycle_email.side_effect = lifecycle.LifecycleEmailDeliveryUnknown()
    mail.run_waiting_room_email()
    mail.run_waiting_room_email()
    lifecycle.send_lifecycle_email.assert_called_once()
    assert ('experiments', mail.CAMPAIGN, 'assignments', CONTROL) not in client.rows
