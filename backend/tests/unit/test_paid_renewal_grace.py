"""Renewal lag preserves paid funding without consulting Basic's monthly meter."""

from time import time
from unittest.mock import Mock

import pytest

from models.users import PlanType, Subscription
from utils import subscription as sub

NOW = int(time())


@pytest.fixture
def resolve(monkeypatch):
    monkeypatch.setattr(sub, 'time', Mock(time=lambda: NOW))
    monkeypatch.setattr(sub, 'cloud_admission_upload_scope', lambda *a, **kw: 'full')
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', Mock(return_value=(None, None, None)))
    monkeypatch.setattr(sub.credits, 'enabled', lambda: False)

    def check(plan, late=60, used=180_000, **kwargs):
        stored = Subscription(plan=plan, current_period_end=None if late is None else NOW - late, **kwargs)
        db = Mock()
        read = db.collection.return_value.document.return_value.get
        read.return_value.to_dict.return_value = {'subscription': stored.model_dump()}
        monkeypatch.setattr(sub.users_db, 'db', db)
        cached = Mock(side_effect=AssertionError('duplicate subscription read'))
        monkeypatch.setattr(sub.users_db, 'get_existing_user_subscription_and_fields_cached', cached)
        answer = sub.resolve_transcription_allowance(
            'renewal',
            enforce=True,
            byok_active=False,
            provision_subscription=False,
            usage={'transcription_seconds': used},
        )
        read.assert_called_once()
        cached.assert_not_called()
        return answer

    return check


@pytest.mark.parametrize('plan', [PlanType.unlimited, PlanType.unlimited_v2])
@pytest.mark.parametrize('late', [60, 86340, None])
def test_heavy_renewal(resolve, plan, late):
    answer = resolve(plan, late)
    assert answer.managed and answer.reason == 'paid_renewal_grace'
    assert answer.remaining_seconds is answer.limit_seconds is None


@pytest.mark.parametrize(
    'plan,kwargs',
    [
        ('unlimited', {'late': 86400}),
        ('unlimited', {'late': 86401}),
        ('unlimited', {'cancel_at_period_end': True}),
        ('unlimited', {'status': 'inactive'}),
        ('basic', {}),
        ('basic', {'late': None}),
        ('plus', {'used': 90000}),
    ],
)
def test_no_renewal_funding(resolve, plan, kwargs):
    answer = resolve(plan, **kwargs)
    assert not answer.managed and answer.reason == 'plan_allowance_exhausted'


def test_plus_keeps_cap(resolve):
    answer = resolve('plus', used=89999)
    assert answer.reason == 'paid_renewal_grace'
    assert (answer.remaining_seconds, answer.limit_seconds) == (1, 90000)


@pytest.mark.parametrize('error', [False, True])
def test_supplied_basic_uses_cached_row_and_retries_errors(monkeypatch, error):
    cached = Mock(return_value=(Subscription(plan='unlimited'), {}), side_effect=TimeoutError if error else None)
    monkeypatch.setattr(sub.users_db, 'get_existing_user_subscription_and_fields_cached', cached)
    answer = sub.resolve_transcription_allowance(
        'renewal', enforce=True, byok_active=False, subscription=Subscription()
    )
    cached.assert_called_once_with('renewal', (), firestore_client=None)
    assert answer.reason == ('allowance_unavailable' if error else 'paid_renewal_grace')


def test_supplied_basic_respects_substituted_reader(monkeypatch):
    monkeypatch.setattr(sub.users_db, 'get_existing_user_subscription', lambda uid: Subscription(plan='unlimited'))
    answer = sub.resolve_transcription_allowance(
        'renewal', enforce=True, byok_active=False, subscription=Subscription()
    )
    assert answer.reason == 'paid_renewal_grace'


@pytest.fixture
def batch(monkeypatch):
    from tests.unit.cloud_admission_enrollment import enroll_percent
    from utils import funded_processing
    from utils.batch_pipeline.admission import DispatchPath, batch_admission

    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    enroll_percent(monkeypatch, 100)
    assert not sub.cloud_admission_enabled('renewal')
    assert sub.cloud_admission_upload_scope('renewal', phone_first=True) == 'percent'
    monkeypatch.setattr(sub, 'time', Mock(time=lambda: NOW))
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda uid: True)
    monkeypatch.setattr(sub.credits, 'enabled', lambda: False)
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', Mock(return_value=(None, None, None)))
    db = Mock()
    monkeypatch.setattr(sub.users_db, 'db', db)
    read = db.collection.return_value.document.return_value.get

    monkeypatch.setenv('SUBSCRIPTION_LAUNCH_DATE', '2020-01-01')

    def dispatch(plan='unlimited', end=NOW - 60, used=180_000, error=False, **kwargs):
        stored = Subscription(plan=plan, current_period_end=end, **kwargs)
        read.return_value.to_dict.return_value = {'subscription': stored.model_dump()}
        if error:
            read.side_effect = TimeoutError
        monkeypatch.setattr(
            sub.user_usage_db, 'get_monthly_usage_stats_since', lambda *args: {'transcription_seconds': used}
        )
        answer = batch_admission({'owner_id': 'renewal'}, 1, 'deepgram', path=DispatchPath.BATCH_GPU)
        read.assert_called_once()
        return answer

    return dispatch


def test_percentage_batch_renewal(batch):
    assert batch() == (True, 'entitled')


@pytest.mark.parametrize(
    'kwargs',
    [
        {'plan': 'basic'},
        {'cancel_at_period_end': True},
        {'status': 'inactive'},
        {'end': NOW - 86400},
        {'end': NOW - 86401},
        {'end': 0},
        {'plan': 'plus', 'used': 90000},
    ],
)
def test_percentage_batch_exhausted(batch, kwargs):
    assert batch(**kwargs) == (False, 'allowance_exhausted')


@pytest.mark.parametrize('kwargs', [{'end': None}, {'plan': 'plus', 'used': 89999}])
def test_percentage_batch_paid_limit(batch, kwargs):
    assert batch(**kwargs) == (True, 'entitled')


def test_percentage_batch_read_failure(batch):
    assert batch(error=True) == (False, 'allowance_unavailable')


@pytest.mark.parametrize('percent,used', [(0, 180_000), (100, 17999)])
def test_batch_skips_renewal_outside_scope_or_before_exhaustion(monkeypatch, batch, percent, used):
    from tests.unit.cloud_admission_enrollment import enroll_percent

    enroll_percent(monkeypatch, percent)
    renewal = Mock()
    monkeypatch.setattr(sub, '_renewing_plan', renewal)
    assert batch(used=used) == ((True, 'entitled') if used < 18000 else (False, 'allowance_exhausted'))
    renewal.assert_not_called()


def test_percentage_canceled_stored_plan(batch):
    # A supplied provider status can be terminal even though the persisted
    # SubscriptionStatus enum only contains active and inactive.
    stored = Subscription(plan='unlimited', current_period_end=NOW - 60).model_copy(update={'status': 'canceled'})
    answer = sub.resolve_transcription_allowance(
        'renewal',
        subscription=Subscription(),
        stored_subscription=stored,
        byok_active=False,
        usage={'transcription_seconds': 180_000},
    )
    assert not answer.managed and answer.reason == 'plan_allowance_exhausted'


def test_percentage_supplied_basic_read_failure(monkeypatch, batch):
    monkeypatch.setattr(sub.users_db, 'get_cached_existing_user_subscription', Mock(side_effect=TimeoutError))
    answer = sub.resolve_transcription_allowance(
        'renewal', subscription=Subscription(), byok_active=False, usage={'transcription_seconds': 180_000}
    )
    assert not answer.managed and answer.reason == 'allowance_unavailable'
