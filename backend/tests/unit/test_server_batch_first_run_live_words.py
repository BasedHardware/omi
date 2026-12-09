"""Old app builds in first run keep live words so their voice step can finish (app #27555)."""

import pytest


@pytest.fixture
def anyio_backend():
    return "asyncio"


from config import server_batch
from tests.unit.test_server_batch_auto_language import admission_env, mobile  # noqa: F401  (autouse env)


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


def test_flag_must_be_exactly_true():
    h, _ = mobile(language='en', expected=('en',))
    h.language_profile.primary = 'en'
    h.language_profile.source = 'declared'
    h.batch_record_capture = {}
    h.first_run_live_words = 'yes'
    assert server_batch.request_eligible(h)


def _first_run(platform='ios', version='1.0.605', onboarding_mode=False):
    from types import SimpleNamespace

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
    monkeypatch.setattr(runtime_module.user_db, 'get_user_onboarding_state', lambda uid: reads.append(uid) or state)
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

    monkeypatch.setattr(runtime_module.user_db, 'get_user_onboarding_state', fail)
    assert await _first_run(**kwargs) is False


@pytest.mark.anyio
async def test_runtime_read_failure_keeps_batch(monkeypatch):
    import utils.listen_session_bootstrap as runtime_module

    def boom(_uid):
        raise RuntimeError('firestore down')

    recorded = []
    monkeypatch.setattr(runtime_module.user_db, 'get_user_onboarding_state', boom)
    monkeypatch.setattr(runtime_module, 'record_fallback', lambda **kwargs: recorded.append(kwargs))
    assert await _first_run() is False
    assert recorded and recorded[0]['outcome'] == 'degraded'
