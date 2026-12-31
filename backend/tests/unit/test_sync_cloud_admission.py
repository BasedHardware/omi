from datetime import datetime, timezone
from unittest.mock import Mock

import pytest


from database import users as users_db
from utils.transcription_allowance import TranscriptionAllowance


def _off_loop(answer, seen):
    """A rule read that fails the request if it runs on the event loop, where a flag refresh would block."""
    import asyncio

    def read(*args):
        with pytest.raises(RuntimeError, match='no running event loop'):
            asyncio.get_running_loop()
        seen.append(args)
        return answer

    return read


@pytest.mark.parametrize('scope', ['named', 'full', None])
async def test_the_listen_rule_is_read_off_the_event_loop(monkeypatch, scope):
    from utils import listen_session_bootstrap as bootstrap

    seen = []
    record = Mock()
    monkeypatch.setattr(bootstrap, 'record_cloud_admission_refusal', record)
    monkeypatch.setattr(bootstrap, 'cloud_admission_upload_scope', _off_loop(scope, seen))
    refused = TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted')
    monkeypatch.setattr(bootstrap, 'resolve_transcription_allowance', lambda uid, source=None: refused)
    monkeypatch.setattr(bootstrap.user_db, 'is_exists_user', lambda uid: True)
    monkeypatch.setattr(bootstrap, 'get_user_transcription_preferences', lambda uid: {})
    monkeypatch.setattr(bootstrap, 'FAIR_USE_ENABLED', False)
    base = await bootstrap.load_listen_connect_base('uid', source='omi', use_custom_stt=False)
    assert base.user_has_credits is False
    assert seen == [('uid', False)]
    if scope is None:
        record.assert_not_called()
    else:
        record.assert_called_once_with('unknown', 'listen_refused', scope)


@pytest.fixture(
    params=[
        pytest.param((60, {}, True), id='heavy-mid-month'),
        pytest.param((86340, {}, True), id='last-minute'),
        pytest.param((None, {}, True), id='missing-end'),
        pytest.param((86400, {}, False), id='expired'),
        pytest.param((60, {'cancel_at_period_end': True}, False), id='scheduled-cancel'),
        pytest.param((60, {'status': 'inactive'}, False), id='inactive'),
    ]
)
def renewal(request, monkeypatch):
    from models.users import Subscription
    from utils import subscription as sub

    late, fields, admitted = request.param
    end = None if late is None else int(datetime.now(timezone.utc).timestamp()) - late
    stored = Subscription(plan='unlimited', current_period_end=end, **fields)
    db = Mock()
    snapshot = db.collection.return_value.document.return_value.get.return_value
    snapshot.to_dict.return_value = {'subscription': stored.model_dump()}
    monkeypatch.setattr(users_db, 'db', db)
    monkeypatch.setattr(users_db, 'user_snapshot', Mock(return_value=snapshot))
    monkeypatch.setattr(users_db, 'lever_enabled', lambda *args: False)
    monkeypatch.setattr(users_db, 'is_byok_active', Mock(return_value=False))
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', Mock(return_value=(None, None, 1)))
    monkeypatch.setattr(sub.credits, 'enabled', lambda: False)
    usage = Mock(return_value={'transcription_seconds': 180000})
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', usage)
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    yield admitted
    usage.assert_not_called()


def test_listen_and_batch_renewal(monkeypatch, renewal):
    from tests.unit.cloud_admission_enrollment import enroll_full
    from utils import stt_cap_dispatch, subscription as sub

    enroll_full(monkeypatch)
    monkeypatch.setattr(stt_cap_dispatch, 'offline_admission_enabled', lambda *args: True)
    expected = 'paid_renewal_grace' if renewal else 'plan_allowance_exhausted'
    assert sub.has_transcription_credits('renewal') is renewal
    assert sub.resolve_transcription_allowance('renewal').reason == expected
    assert stt_cap_dispatch.funded_allowance('renewal', lane='batch', ready_usage_only=True).reason == expected
