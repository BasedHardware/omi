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
