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
def percentage_account(monkeypatch):
    from tests.unit.cloud_admission_enrollment import enroll_percent
    from utils import funded_processing

    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_COHORT', 'all')
    monkeypatch.setenv('STT_CAP_DISPATCH_LANES', 'live')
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

    def configure(plan='unlimited', end=NOW - 60, used=180_000, error=False, **kwargs):
        stored = Subscription(plan=plan, current_period_end=end, **kwargs)
        read.return_value.to_dict.return_value = {'subscription': stored.model_dump()}
        if error:
            read.side_effect = TimeoutError
        monkeypatch.setattr(
            sub.user_usage_db, 'get_monthly_usage_stats_since', lambda *args: {'transcription_seconds': used}
        )
        return read

    return configure


@pytest.fixture
def batch(percentage_account):
    from utils.batch_pipeline.admission import DispatchPath, batch_admission

    def dispatch(**kwargs):
        read = percentage_account(**kwargs)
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'percent,kwargs,funded',
    [
        (100, {}, True),
        (100, {'plan': 'basic'}, False),
        (100, {'status': 'inactive'}, False),
        (100, {'cancel_at_period_end': True}, False),
        (100, {'end': NOW - 86400}, False),
        (100, {'end': NOW - 86401}, False),
        (100, {'plan': 'plus', 'used': 90000}, False),
        (0, {}, False),
    ],
)
async def test_listen_and_go_cover_without_upload(monkeypatch, percentage_account, percent, kwargs, funded):
    from tests.unit.cloud_admission_enrollment import enroll_percent
    from utils.batch_pipeline.go_paid_release import cover
    from utils.stt_cap_dispatch import LiveAdmission

    enroll_percent(monkeypatch, percent)
    percentage_account(**kwargs)
    live = LiveAdmission('renewal')
    await live.refresh()
    assert live.managed is funded
    assert live.reason == ('paid_renewal_grace' if funded else 'plan_allowance_exhausted')
    claim = cover('renewal')
    if funded:
        assert claim and claim[0] == 'funded'
    else:
        assert claim is None


@pytest.mark.asyncio
async def test_listen_and_go_cover_retry_failed_read(percentage_account):
    from utils.batch_pipeline.go_paid_release import GoAdmissionUnavailable, cover
    from utils.stt_cap_dispatch import LiveAdmission

    percentage_account(error=True)
    live = LiveAdmission('renewal')
    await live.refresh()
    assert not live.managed and live.reason == 'allowance_unavailable'
    with pytest.raises(GoAdmissionUnavailable):
        cover('renewal')


@pytest.mark.asyncio
async def test_fresh_parakeet_retry_keeps_renewal_grace(monkeypatch, percentage_account):
    from tests.unit.test_batch_pipeline_admission import setup, tokens
    from utils.batch_pipeline import admission

    store, queue, lease, _ = setup(monkeypatch, fresh=True, lane='fresh')
    read = percentage_account(error=True)
    receipt = await admission.authorize(store, tokens(lease), now=1)
    assert receipt['held_reason'] == {'segment': 'allowance_unavailable'}
    assert queue.defer(
        'segment',
        lease.token,
        1,
        receipt['retry_after']['segment'],
        held_reason='allowance_unavailable',
        admission_refused=True,
    )

    read.side_effect = None
    dispatch = Mock(wraps=admission.batch_admission)
    monkeypatch.setattr(admission, 'batch_admission', dispatch)
    due = store.rows['jobs', 'segment']['available_at']
    queue.recover(due)
    retry = queue.pull(due)[0]
    receipt = await admission.authorize(store, tokens(retry), now=due)
    assert dispatch.call_args.args[2] == 'parakeet'
    assert receipt['allowed'] == ['segment']
    assert store.rows['jobs', 'segment']['compute_decision']['reason'] == 'entitled'


@pytest.mark.asyncio
@pytest.mark.parametrize('with_credit', [False, True])
async def test_plus_at_limit_keeps_only_support_credit_during_renewal(monkeypatch, percentage_account, with_credit):
    from utils.batch_pipeline.go_paid_release import cover
    from utils.stt_cap_dispatch import LiveAdmission

    grant = {'grant': {'seconds': 600, 'granted_at': NOW, 'expires_at': NOW + 86400}} if with_credit else None
    monkeypatch.setattr(sub.credits, 'time', sub.time)
    monkeypatch.setattr(sub.credits, 'enabled', lambda: True)
    monkeypatch.setattr(sub.credits, 'read_credit', Mock(return_value=grant))

    async def funding(plan, end):
        percentage_account(plan=plan, end=end, used=90000)
        first_device_paired_at = NOW - 3600
        monkeypatch.setattr(
            sub.cloud_admission_grace, 'read_funding', Mock(return_value=(None, grant, first_device_paired_at))
        )
        live = LiveAdmission('renewal')
        await live.refresh()
        claim = cover('renewal')
        return live.managed, live.reason, live.remaining, claim[0] if claim else None

    if not with_credit:
        # The same pairing must open the window for exhausted Basic on both paths.
        assert await funding('basic', None) == (True, 'first_pairing_window', None, 'funded')

    on_time = await funding('plus', NOW + 86400)
    late = await funding('plus', NOW - 60)
    assert late == on_time
    if with_credit:
        assert late == (True, 'support_credit', 600, 600)
    else:
        assert late == (False, 'plan_allowance_exhausted', 0, None)
