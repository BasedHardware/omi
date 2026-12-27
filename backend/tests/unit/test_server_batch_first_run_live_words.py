"""Old app builds in first run keep live words so their voice step can finish (app #27555)."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def fresh_onboarded_cache():
    from utils import listen_session_bootstrap

    listen_session_bootstrap._onboarded_uids.clear()
    yield
    listen_session_bootstrap._onboarded_uids.clear()


from config import server_batch
from routers.listen import conversations
from tests.unit.test_server_batch_auto_language import admission_env, mobile  # noqa: F401  (autouse env)
from utils.conversations import lifecycle


@pytest.fixture
def first_run_capture():
    now = datetime(2026, 12, 9, tzinfo=timezone.utc)
    h, row = mobile(language='en', expected=('en',))
    h.language_profile.primary = 'en'
    h.language_profile.source = 'declared'
    h.first_run_live_words = True
    h.request.websocket = SimpleNamespace(close=AsyncMock())
    h.client_device_context.client_device_id = None
    h.conversation_creation_timeout = 120
    h.client_conversation_id = None
    h.recording_session_id = 'session'
    h.recording_session_ids_by_conversation = {}
    h.speakers = None
    h.server_batch_only = False
    h.server_batch_initialized = False
    h.state = SimpleNamespace(active=True, close_code=None, current_conversation_id=None)
    row.update(started_at=now, finished_at=now)
    controller = conversations.LiveConversationController(h, clock=lambda: now)
    controller._claim_batch_producer = AsyncMock(return_value=True)
    controller._persist_policy_and_arm_quiet_check = AsyncMock()
    controller._refresh_speakers = AsyncMock()
    controller.send_conversation_session = Mock()
    return h, row, controller


def _resume_binding(row):
    return {
        'requires_rollover': False,
        'conversation_id': row['id'],
        'conversation_snapshot_known': True,
        'conversation_snapshot': row,
    }


@pytest.mark.parametrize(
    'platform,version,expected',
    [
        ('ios', '1.0.603', True),
        ('ios', '1.0.605', True),
        ('ios', '1.0.605+1700', True),
        ('ios', '1.0.606', False),
        ('ios', '1.0.602', False),
        ('android', '1.0.606', True),
        ('android', '1.0.607', False),
        ('android', '1.0.603', True),
        ('macos', '1.0.605', False),
        ('ios', None, False),
        ('ios', 'garbage', False),
        (None, '1.0.605', False),
    ],
)
def test_build_range(platform, version, expected):
    assert server_batch.first_run_live_words_build(platform, version) is expected


def test_first_run_session_on_old_build_stays_live_and_unowned():
    h, _ = mobile(language='en', expected=('en',))
    h.language_profile.primary = 'en'
    h.language_profile.source = 'declared'
    h.batch_record_capture = {}
    assert server_batch.request_eligible(h)  # Today: batch-only, no live words.
    h.first_run_live_words = True
    assert server_batch.request_reason(h) == 'first_run_voice'
    assert not server_batch.request_eligible(h)  # No batch custody is reserved.
    assert not server_batch.suppress_live(h)  # Live words reach the voice step.


def test_first_run_policy_keeps_existing_batch_custody():
    h, row = mobile(language='en', expected=('en',))
    h.language_profile.primary = 'en'
    h.language_profile.source = 'declared'
    assert server_batch.owned(row)
    assert server_batch.suppress_live(h)

    h.first_run_live_words = True

    assert not server_batch.request_eligible(h)
    assert server_batch.request_eligible(h, existing_capture=True)
    assert server_batch.capture_compatible(h, row)
    assert server_batch.suppress_live(h)


@pytest.mark.anyio
@pytest.mark.parametrize('path', ['client_id', 'legacy'])
async def test_prepare_resumes_live_capture_before_stt_admission(path, first_run_capture):
    h, row, controller = first_run_capture
    row.pop('record_lane_owner')
    row['external_data'] = {}
    h.batch_record_capture = None
    if path == 'client_id':
        h.client_conversation_id = row['id']
    h._policy_resume_candidate = row
    h.persistence = SimpleNamespace(call=AsyncMock(side_effect=[_resume_binding(row), None]))

    await controller.prepare()

    assert h.state.current_conversation_id == row['id']
    assert h.state.active
    h.request.websocket.close.assert_not_awaited()
    assert not server_batch.suppress_live(h)  # The receiver can initialize a live provider.


@pytest.mark.anyio
async def test_batch_only_rollover_refuses_unowned_continuation(first_run_capture):
    h, owned, controller = first_run_capture
    h.server_batch_only = server_batch.suppress_live(h)
    h.server_batch_initialized = True
    assert h.server_batch_only
    h.state.current_conversation_id = owned['id']
    h.client_conversation_id = owned['id']
    row = dict(owned, id='unowned', external_data={})
    row.pop('record_lane_owner')
    pointer = {'conversation_id': row['id'], 'recording_session_id': 'other-session'}
    h.persistence = SimpleNamespace(call=AsyncMock(side_effect=[pointer, _resume_binding(row)]))

    await controller.create_new_in_progress_conversation(rollover=True)

    h.request.websocket.close.assert_awaited_once_with(code=1013, reason='Capture policy changed; reconnect')
    assert h.state.close_code == 1013
    assert not h.state.active
    controller.send_conversation_session.assert_not_called()
    controller._persist_policy_and_arm_quiet_check.assert_not_awaited()
    controller._claim_batch_producer.assert_not_awaited()
    assert h.persistence.call.await_count == 2


@pytest.mark.anyio
async def test_first_run_batch_only_rollover_reserves_successor(first_run_capture, monkeypatch):
    h, row, controller = first_run_capture
    h.server_batch_only = server_batch.suppress_live(h)
    h.server_batch_initialized = True
    assert h.server_batch_only
    assert not server_batch.request_eligible(h)
    h.state.current_conversation_id = row['id']
    h.request.conversation_role = None
    h.request.geolocation = None
    controller._active_calendar_meeting = AsyncMock(return_value=None)
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'false')
    monkeypatch.setattr(conversations.redis_db, 'get_user_data_protection_level', lambda _uid: 'standard')
    save = Mock()
    monkeypatch.setattr(lifecycle.conversations_db, 'upsert_conversation_with_lifecycle', save)

    async def call(fn, *args, **kwargs):
        if fn is lifecycle.open_live_recording_session:
            return {'requires_rollover': False, 'conversation_id': args[2]}
        if fn is lifecycle.create_in_progress_conversation:
            return fn(*args, **kwargs)
        assert fn is conversations.redis_db.set_in_progress_conversation_id

    h.persistence = SimpleNamespace(call=call)

    await controller.create_new_in_progress_conversation(rollover=True)

    save.assert_called_once()
    successor = save.call_args.args[1]
    assert successor['id'] != row['id']
    assert successor['record_lane_owner'] == 'batch_live_v1'
    assert successor['external_data'][server_batch.MARKER] is True
    assert server_batch.owned(h.batch_record_capture)
    assert h.state.current_conversation_id == successor['id']
    assert h.state.active
    h.request.websocket.close.assert_not_awaited()


def test_flag_must_be_exactly_true():
    h, _ = mobile(language='en', expected=('en',))
    h.language_profile.primary = 'en'
    h.language_profile.source = 'declared'
    h.batch_record_capture = {}
    h.first_run_live_words = 'yes'
    assert server_batch.request_eligible(h)


def _first_run(platform='ios', version='1.0.605', onboarding_mode=False):
    from utils.listen_session_bootstrap import load_first_run_live_words

    return load_first_run_live_words(
        SimpleNamespace(uid='new-owner', onboarding_mode=onboarding_mode),
        SimpleNamespace(platform=platform, app_version=version),
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    'state,expected',
    [
        ({}, True),
        ({'acquisition_source': 'TikTok'}, True),
        ({'completed': True}, False),
        ({'device_onboarding_completed': True}, False),
        ({'completed': True, 'device_onboarding_completed': True}, False),
        ('not-a-dict', False),
    ],
)
async def test_runtime_reads_first_run_only_for_old_builds(monkeypatch, state, expected):
    import utils.listen_session_bootstrap as runtime_module

    reads = []
    monkeypatch.setattr(runtime_module.user_db, 'get_user_onboarding_field', lambda uid: reads.append(uid) or state)
    assert await _first_run() is expected
    assert reads == ['new-owner']


@pytest.mark.anyio
@pytest.mark.parametrize(
    'kwargs', [dict(version='1.0.606'), dict(platform='android', version='1.0.607'), dict(onboarding_mode=True)]
)
async def test_runtime_skips_the_read_for_fixed_builds_and_onboarding_sockets(monkeypatch, kwargs):
    import utils.listen_session_bootstrap as runtime_module

    def fail(_uid):
        raise AssertionError('no Firestore read for a fixed build')

    monkeypatch.setattr(runtime_module.user_db, 'get_user_onboarding_field', fail)
    assert await _first_run(**kwargs) is False


@pytest.mark.anyio
async def test_runtime_read_failure_keeps_batch(monkeypatch):
    import utils.listen_session_bootstrap as runtime_module

    def boom(_uid):
        raise RuntimeError('firestore down')

    recorded = []
    monkeypatch.setattr(runtime_module.user_db, 'get_user_onboarding_field', boom)
    monkeypatch.setattr(runtime_module, 'record_fallback', lambda **kwargs: recorded.append(kwargs))
    assert await _first_run() is False
    assert recorded and recorded[0]['outcome'] == 'degraded'


@pytest.mark.anyio
async def test_completed_account_is_read_once_per_process(monkeypatch):
    import utils.listen_session_bootstrap as runtime_module

    reads = []
    monkeypatch.setattr(
        runtime_module.user_db, 'get_user_onboarding_field', lambda uid: reads.append(uid) or {'completed': True}
    )
    assert await _first_run() is False
    assert await _first_run() is False
    assert reads == ['new-owner']


@pytest.mark.anyio
async def test_first_run_account_is_read_on_every_connect(monkeypatch):
    import utils.listen_session_bootstrap as runtime_module

    reads = []
    monkeypatch.setattr(runtime_module.user_db, 'get_user_onboarding_field', lambda uid: reads.append(uid) or {})
    assert await _first_run() is True
    assert await _first_run() is True
    assert reads == ['new-owner', 'new-owner']  # Finishing onboarding must take effect on the next connect.


@pytest.mark.anyio
async def test_slow_read_keeps_batch(monkeypatch):
    import threading

    import utils.listen_session_bootstrap as runtime_module

    recorded = []
    release = threading.Event()  # the read never answers before the budget; released after the assert
    monkeypatch.setattr(runtime_module, 'FIRST_RUN_READ_TIMEOUT_SECONDS', 0.5)
    monkeypatch.setattr(runtime_module.user_db, 'get_user_onboarding_field', lambda uid: release.wait(10) and {})
    monkeypatch.setattr(runtime_module, 'record_fallback', lambda **kwargs: recorded.append(kwargs))
    try:
        assert await _first_run() is False
    finally:
        release.set()
    assert recorded and recorded[0]['outcome'] == 'degraded'


def test_onboarding_field_read_is_projected():
    from database import users

    calls = []

    class Doc:
        def __init__(self, uid):
            self.uid = uid

        def get(self, field_paths=None):
            calls.append((self.uid, field_paths))
            return SimpleNamespace(exists=True, to_dict=lambda: {'onboarding': {'completed': True}})

    client = SimpleNamespace(collection=lambda name: SimpleNamespace(document=Doc))
    assert users.get_user_onboarding_field('u1', firestore_client=client) == {'completed': True}
    assert calls == [('u1', ['onboarding'])]
    missing = SimpleNamespace(
        collection=lambda name: SimpleNamespace(
            document=lambda uid: SimpleNamespace(get=lambda field_paths=None: SimpleNamespace(exists=False))
        )
    )
    assert users.get_user_onboarding_field('u2', firestore_client=missing) == {}
