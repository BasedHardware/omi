"""Wiring tests: free-tier monthly chat quota gate on user-initiated LLM endpoints.

Regression for the enforcement-coverage gap where a free user past
FREE_CHAT_QUESTIONS_PER_MONTH could still trigger managed LLM spend through
daily-summary regeneration, goal progress extraction, app description
generation, and the omni realtime relay. Each test proves the endpoint calls
the shared gate BEFORE doing LLM work and lets the 402 propagate.

`enforce_chat_quota`'s own decision logic is covered in test_chat_quota.py;
these tests only pin the call-site wiring, so the gate is patched at each
router module (the sanctioned monkeypatch-on-module seam).
"""

import asyncio
import os
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-fake-for-unit-tests')
os.environ.setdefault('DEEPGRAM_API_KEY', 'dg-test-fake-for-unit-tests')
os.environ.setdefault('GOOGLE_API_KEY', 'goog-test-fake-for-unit-tests')
os.environ.setdefault('ANTHROPIC_API_KEY', 'ant-test-fake-for-unit-tests')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

from fastapi import HTTPException
from testing.import_isolation import AutoMockModule, stub_modules

_BACKEND = Path(__file__).resolve().parents[2]


def _make_fakes() -> dict:
    fakes: dict = {
        "database._client": AutoMockModule("database._client"),
        "database.redis_db": AutoMockModule("database.redis_db"),
        "database.conversations": AutoMockModule("database.conversations"),
        "database.memories": AutoMockModule("database.memories"),
        "database.chat": AutoMockModule("database.chat"),
        "database.users": AutoMockModule("database.users"),
        "database.user_usage": AutoMockModule("database.user_usage"),
        "database.llm_usage": AutoMockModule("database.llm_usage"),
        "database.announcements": AutoMockModule("database.announcements"),
        "database.notifications": AutoMockModule("database.notifications"),
        "database.daily_summaries": AutoMockModule("database.daily_summaries"),
        "database.app_review_config": AutoMockModule("database.app_review_config"),
        "database.webhook_health": AutoMockModule("database.webhook_health"),
        "database.action_items": AutoMockModule("database.action_items"),
        "database.goals": AutoMockModule("database.goals"),
        "database.workstreams": AutoMockModule("database.workstreams"),
        "database.apps": AutoMockModule("database.apps"),
        "utils.other.storage": AutoMockModule("utils.other.storage"),
        "utils.apps": AutoMockModule("utils.apps"),
        "utils.stripe": AutoMockModule("utils.stripe"),
        "utils.twilio_service": AutoMockModule("utils.twilio_service"),
        "utils.notifications": AutoMockModule("utils.notifications"),
        "utils.llm.external_integrations": AutoMockModule("utils.llm.external_integrations"),
        "utils.llm.goals": AutoMockModule("utils.llm.goals"),
        "utils.llm.persona": AutoMockModule("utils.llm.persona"),
        "utils.llm.app_generator": AutoMockModule("utils.llm.app_generator"),
        "utils.llm.app_generation_prompts": AutoMockModule("utils.llm.app_generation_prompts"),
        "utils.llm.usage_tracker": AutoMockModule("utils.llm.usage_tracker"),
        "utils.llm.clients": AutoMockModule("utils.llm.clients"),
        "utils.llm.gateway_client": AutoMockModule("utils.llm.gateway_client"),
    }

    streaming = ModuleType("utils.stt.streaming")
    streaming.deepgram_nova3_multi_languages = ['en']
    fakes["utils.stt.streaming"] = streaming

    return fakes


@pytest.fixture(scope="module", autouse=True)
def _quota_gate_isolation():
    with stub_modules(_make_fakes()):
        # Warm the heavy router import graphs during fixture setup so the
        # first test's call phase doesn't pay them (fast-unit CPU guard).
        import routers.apps  # noqa: F401
        import routers.goals  # noqa: F401
        import routers.omni_relay  # noqa: F401
        import routers.users  # noqa: F401

        yield


def _quota_402() -> HTTPException:
    return HTTPException(status_code=402, detail={'error': 'quota_exceeded'})


# ---------------------------------------------------------------------------
# routers/users.py — daily summary test + regenerate
# ---------------------------------------------------------------------------


class TestDailySummaryGates:
    def test_test_daily_summary_blocked_past_cap(self):
        import routers.users as users_router

        with patch.object(users_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate, patch.object(
            users_router, 'notification_db'
        ) as notif_db:
            with pytest.raises(HTTPException) as exc_info:
                users_router.test_daily_summary(request=None, uid='u1', x_app_platform='macos')
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')
            notif_db.get_user_time_zone.assert_not_called()

    def test_regenerate_daily_summary_blocked_past_cap(self):
        import routers.users as users_router

        with patch.object(users_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate, patch.object(
            users_router, 'daily_summaries_db'
        ) as summaries_db:
            with pytest.raises(HTTPException) as exc_info:
                users_router.regenerate_daily_summary('summary-1', uid='u1', x_app_platform='macos')
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')
            summaries_db.get_daily_summary.assert_not_called()

    def test_create_user_daily_summary_blocked_past_cap(self):
        import routers.users as users_router

        request = users_router.CreateDailySummaryRequest(date='2026-08-20')
        with patch.object(users_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate, patch.object(
            users_router, 'notification_db'
        ) as notif_db, patch.object(users_router, 'daily_summaries_db') as summaries_db, patch.object(
            users_router, 'generate_daily_summary_on_demand'
        ) as generate:
            notif_db.get_user_time_zone.return_value = 'UTC'
            summaries_db.get_daily_summary_by_date.return_value = None
            with pytest.raises(HTTPException) as exc_info:
                users_router.create_user_daily_summary(request, uid='u1', x_app_platform='macos')
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')
            # A stored recap is looked up first (it costs nothing), but nothing is generated.
            generate.assert_not_called()

    def test_regenerate_daily_summary_allowed_proceeds(self):
        import routers.users as users_router

        with patch.object(users_router, 'enforce_chat_quota') as gate, patch.object(
            users_router, 'daily_summaries_db'
        ) as summaries_db:
            summaries_db.get_daily_summary.return_value = None
            with pytest.raises(HTTPException) as exc_info:
                users_router.regenerate_daily_summary('summary-1', uid='u1', x_app_platform='macos')
            # Gate passed; endpoint proceeded to the summary lookup (404, not 402).
            assert exc_info.value.status_code == 404
            gate.assert_called_once()
            summaries_db.get_daily_summary.assert_called_once_with('u1', 'summary-1', reader='owner')


# ---------------------------------------------------------------------------
# routers/goals.py — progress extraction
# ---------------------------------------------------------------------------


class TestGoalsGate:
    def test_extract_progress_blocked_past_cap(self):
        import routers.goals as goals_router

        with patch.object(goals_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate, patch.object(
            goals_router, 'extract_and_update_goal_progress'
        ) as llm:
            request = goals_router.ProgressExtractRequest(text='ran 5k today')
            with pytest.raises(HTTPException) as exc_info:
                goals_router.extract_and_update_progress(request, uid='u1', x_app_platform='macos')
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')
            llm.assert_not_called()

    def test_extract_progress_allowed_proceeds(self):
        import routers.goals as goals_router

        with patch.object(goals_router, 'enforce_chat_quota') as gate, patch.object(
            goals_router, 'extract_and_update_goal_progress', return_value=None
        ) as llm:
            request = goals_router.ProgressExtractRequest(text='ran 5k today')
            result = goals_router.extract_and_update_progress(request, uid='u1', x_app_platform='macos')
            assert result == {'updated': False, 'reason': 'No active goal'}
            gate.assert_called_once()
            llm.assert_called_once_with('u1', 'ran 5k today')


# ---------------------------------------------------------------------------
# routers/apps.py — app description generators
# ---------------------------------------------------------------------------


class TestAppGeneratorGates:
    def test_generate_description_blocked_past_cap(self):
        import routers.apps as apps_router

        with patch.object(apps_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate, patch.object(
            apps_router, 'generate_description'
        ) as llm:
            data = apps_router.GenerateDescriptionRequest(name='My App', description='does things')
            with pytest.raises(HTTPException) as exc_info:
                apps_router.generate_description_endpoint(data, uid='u1', x_app_platform='macos')
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')
            llm.assert_not_called()

    def test_generate_description_emoji_blocked_past_cap(self):
        import routers.apps as apps_router

        with patch.object(apps_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate:
            data = apps_router.GenerateDescriptionEmojiRequest(name='My App', prompt='be helpful')
            with pytest.raises(HTTPException) as exc_info:
                apps_router.generate_description_and_emoji_endpoint(data, uid='u1', x_app_platform='macos')
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')

    def test_generate_app_blocked_past_cap(self):
        # Regression for #12715: generate_app_endpoint tracked spend via
        # track_usage but never called enforce_chat_quota, unlike the sibling
        # description generators above — a free user past cap could still
        # trigger billable AI app-config generation.
        import routers.apps as apps_router

        with patch.object(apps_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate:
            data = apps_router.GenerateAppRequest(prompt='an app that summarizes my meetings')
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(apps_router.generate_app_endpoint(data, uid='u1', x_app_platform='macos'))
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')

    def test_generate_app_icon_blocked_past_cap(self):
        # Regression for #12715: same gap as generate_app_endpoint, for the
        # DALL-E icon generator (also billed under Features.APP_GENERATOR).
        import routers.apps as apps_router

        with patch.object(apps_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate:
            data = apps_router.GenerateAppIconRequest(name='My App', description='does things', category='other')
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(apps_router.generate_app_icon_endpoint(data, uid='u1', x_app_platform='macos'))
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')

    def test_generate_prompts_blocked_past_cap(self):
        # The last ungated managed-spend route in this router. #12739 closed
        # /v1/app/generate and /v1/app/generate-icon; generate_sample_prompts_endpoint
        # still ran the same Features.APP_GENERATOR spend behind rate limiting alone,
        # so a free user past cap could keep drawing billable suggestions from it.
        import routers.apps as apps_router

        with patch.object(apps_router, 'enforce_chat_quota', side_effect=_quota_402()) as gate, patch(
            'utils.llm.clients.get_llm'
        ) as llm:
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(apps_router.generate_sample_prompts_endpoint(uid='u1', x_app_platform='macos'))
            assert exc_info.value.status_code == 402
            gate.assert_called_once_with('u1', platform='macos')
            llm.assert_not_called()

    def test_generate_prompts_proceeds_within_cap(self):
        import routers.apps as apps_router

        with patch.object(apps_router, 'enforce_chat_quota') as gate, patch('utils.llm.clients.get_llm') as llm:
            llm.return_value.ainvoke = AsyncMock(return_value=SimpleNamespace(content='["a","b","c","d","e"]'))
            asyncio.run(apps_router.generate_sample_prompts_endpoint(uid='u1', x_app_platform='macos'))
            gate.assert_called_once_with('u1', platform='macos')
            llm.assert_called_once()


# ---------------------------------------------------------------------------
# routers/omni_relay.py — realtime relay WebSocket
# ---------------------------------------------------------------------------


def _fake_websocket(provider: str = 'gemini') -> MagicMock:
    ws = MagicMock()
    ws.headers = {'authorization': 'Bearer token'}
    ws.query_params = {'provider': provider}
    ws.close = AsyncMock()
    ws.accept = AsyncMock()
    return ws


async def _passthrough_run_blocking(_executor, fn, *args, **kwargs):
    return fn(*args, **kwargs)


class TestOmniRelayGate:
    @pytest.mark.parametrize('fence, code', [('deletion', 4005), ('cutover', 4006), ('plane', 1013)])
    def test_account_admission_precedes_byok_quota_and_provider(self, monkeypatch, fence, code):
        from fastapi import WebSocketException
        import routers.omni_relay as relay
        from utils.other import endpoints

        ws = _fake_websocket()
        ws.url.path = '/v1/omni/relay'
        monkeypatch.setattr(relay, 'raise_if_gateway_feature_mode_blocks_direct_model_surface', lambda _: None)
        monkeypatch.setattr(endpoints, 'run_blocking', _passthrough_run_blocking)
        monkeypatch.setattr(endpoints, '_verify_ws_auth', lambda authz, *_: 'u1')
        monkeypatch.setattr(
            endpoints, 'get_user_deletion_wipe_status', lambda uid: 'pending_deletion' if fence == 'deletion' else None
        )
        monkeypatch.setattr(endpoints, 'cutover_enforcement_enabled', lambda: True)
        cutover = MagicMock(side_effect=WebSocketException(code=4006, reason='cutover') if fence == 'cutover' else None)
        monkeypatch.setattr(endpoints, 'enforce_account_cutover_ws_access', cutover)
        monkeypatch.setattr(endpoints.directory_routing, 'routing_off', lambda: False)
        plane = MagicMock(side_effect=WebSocketException(code=1013, reason='directory_routing_unavailable'))
        monkeypatch.setattr(endpoints, '_resolve_request_plane_ws', plane)
        with patch.object(endpoints, 'validate_byok_websocket_keys') as validate, patch.object(
            relay, 'get_chat_quota_snapshot'
        ) as quota, patch.object(relay.websockets, 'connect') as connect:
            asyncio.run(relay.omni_relay(ws))
        ws.close.assert_awaited_once()
        assert ws.close.await_args.kwargs['code'] == code
        ws.accept.assert_not_awaited()
        validate.assert_not_called()
        quota.assert_not_called()
        connect.assert_not_called()
        if fence == 'deletion':
            cutover.assert_not_called()
        else:
            cutover.assert_called_once_with('u1', path=ws.url.path, headers=ws.headers)
        if fence == 'plane':
            plane.assert_called_once_with('u1')
        else:
            plane.assert_not_called()

    def test_relay_closes_for_free_user_past_cap(self):
        import routers.omni_relay as relay
        from models.users import PlanType

        ws = _fake_websocket()
        with patch.object(relay, 'raise_if_gateway_feature_mode_blocks_direct_model_surface'), patch.object(
            relay, 'run_blocking', _passthrough_run_blocking
        ), patch.object(relay, 'get_current_user_uid_ws_listen', return_value='u1'), patch.object(
            relay, 'get_byok_keys', return_value={}
        ), patch.object(
            relay.users_db, 'is_byok_active', return_value=False
        ), patch.object(
            relay, 'get_chat_quota_snapshot', return_value={'plan': PlanType.basic, 'allowed': False}
        ) as snapshot:
            asyncio.run(relay.omni_relay(ws))
            snapshot.assert_called_once_with('u1', 'desktop')
            ws.close.assert_awaited_once_with(code=1008, reason='quota_exceeded')
            ws.accept.assert_not_awaited()

    def test_relay_skips_quota_for_byok_session_with_provider_key(self):
        import routers.omni_relay as relay

        # BYOK key for THIS session's provider + genuine enrollment → exempt.
        # _upstream is forced to error so the handler exits right after the gate.
        ws = _fake_websocket(provider='gemini')
        with patch.object(relay, 'raise_if_gateway_feature_mode_blocks_direct_model_surface'), patch.object(
            relay, 'run_blocking', _passthrough_run_blocking
        ), patch.object(relay, 'get_current_user_uid_ws_listen', return_value='u1'), patch.object(
            relay, 'get_byok_keys', return_value={'gemini': 'sk-user'}
        ), patch.object(
            relay.users_db, 'is_byok_active', return_value=True
        ), patch.object(
            relay, '_upstream', return_value=(None, 'forced-exit')
        ), patch.object(
            relay, 'get_chat_quota_snapshot'
        ) as snapshot:
            asyncio.run(relay.omni_relay(ws))
            snapshot.assert_not_called()
            ws.close.assert_awaited_once()
            assert ws.close.await_args.kwargs.get('code') == 1011

    def test_relay_deepgram_only_byok_does_not_skip_quota(self):
        # Regression: a deepgram-only BYOK header must NOT exempt the session —
        # _upstream would fall back to Omi's platform key (the bypass
        # enforce_chat_quota explicitly guards against).
        import routers.omni_relay as relay
        from models.users import PlanType

        ws = _fake_websocket(provider='gemini')
        with patch.object(relay, 'raise_if_gateway_feature_mode_blocks_direct_model_surface'), patch.object(
            relay, 'run_blocking', _passthrough_run_blocking
        ), patch.object(relay, 'get_current_user_uid_ws_listen', return_value='u1'), patch.object(
            relay, 'get_byok_keys', return_value={'deepgram': 'dg-user'}
        ), patch.object(
            relay.users_db, 'is_byok_active', return_value=True
        ), patch.object(
            relay, 'get_chat_quota_snapshot', return_value={'plan': PlanType.basic, 'allowed': False}
        ) as snapshot:
            asyncio.run(relay.omni_relay(ws))
            snapshot.assert_called_once_with('u1', 'desktop')
            ws.close.assert_awaited_once_with(code=1008, reason='quota_exceeded')

    def test_relay_allows_free_user_under_cap(self):
        import routers.omni_relay as relay
        from models.users import PlanType

        ws = _fake_websocket(provider='unsupported-provider')
        with patch.object(relay, 'raise_if_gateway_feature_mode_blocks_direct_model_surface'), patch.object(
            relay, 'run_blocking', _passthrough_run_blocking
        ), patch.object(relay, 'get_current_user_uid_ws_listen', return_value='u1'), patch.object(
            relay, 'get_byok_keys', return_value={}
        ), patch.object(
            relay.users_db, 'is_byok_active', return_value=False
        ), patch.object(
            relay, 'get_chat_quota_snapshot', return_value={'plan': PlanType.basic, 'allowed': True}
        ):
            asyncio.run(relay.omni_relay(ws))
            # Past the quota gate; exits at provider validation (1011), not 1008.
            ws.close.assert_awaited_once()
            assert ws.close.await_args.kwargs.get('code') == 1011
