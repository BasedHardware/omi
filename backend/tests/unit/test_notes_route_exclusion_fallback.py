"""SCA-5512: an account data-policy route 404 reroutes notes instead of failing."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

# firebase_admin reaches google.auth.credentials lazily; keep the import order of
# the other notes suites so an earlier module's import cannot break this one.
import google.auth.credentials  # noqa: F401

from models.structured import Structured
from testing.import_isolation import stub_modules

# This module registers process-global Prometheus counters at import. Keep it
# cached outside the scoped import cleanup so a later fixture does not register
# the same collectors a second time in a combined run.
import utils.llm.shaped_agent  # noqa: F401
from utils.llm import provider_route_errors
from utils.llm.model_config import BYOK_OPENROUTER_ZDR_NOTES_MODEL

OPENROUTER_MODEL = 'google/gemini-2.5-flash-lite'

_NOTES_JSON = json.dumps(
    {
        'title': 'ZDR Route Retry',
        'overview': 'The retry model wrote the notes.',
        'emoji': '🔁',
        'category': 'technology',
        'sections': [
            {
                'heading': 'Agent operations',
                'body_markdown': '- Ash runs long-running agents.',
                'source_segment_ids': ['s1'],
            }
        ],
        'action_items': [],
        'events': [],
    }
)


class _RouteError(Exception):
    """The provider's 404 as the OpenAI SDK surfaces it: status plus parsed body."""

    def __init__(self, body, status_code=404):
        super().__init__('provider request failed')
        self.status_code = status_code
        self.body = body


class _ByokNotesModel:
    """The direct BYOK OpenRouter notes client: one model on the user's own key."""

    def __init__(self, replies):
        self.model_name = OPENROUTER_MODEL
        self.openai_api_base = provider_route_errors.OPENROUTER_BASE_URL
        self._replies = replies
        self.calls = []

    def model_copy(self, update):
        clone = _ByokNotesModel(self._replies)
        clone.model_name = update.get('model_name', self.model_name)
        clone.calls = self.calls
        return clone

    async def ainvoke(self, messages):
        self.calls.append(self.model_name)
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(content=reply)


def _zdr_route_404():
    return _RouteError(
        {
            'error': {
                'message': (
                    '0 endpoints out of 1 requested are available matching your guardrail restrictions and data '
                    'policy. ZDR violation (account settings): 1 endpoint excluded; configurable at '
                    'https://openrouter.ai/settings/privacy'
                ),
                'code': 404,
                'metadata': {
                    'input_endpoint_count': 1,
                    'ineligibility_reasons': [{'reason': 'zdr-violation-by-account', 'endpoint_count': 1}],
                },
            }
        }
    )


def test_zdr_route_404_is_classified_from_metadata():
    exclusion = provider_route_errors.provider_route_exclusion(_zdr_route_404())

    assert exclusion == provider_route_errors.RouteExclusion(
        reason=provider_route_errors.ZDR_ACCOUNT_REASON, excluded_endpoints=1
    )


def test_guardrail_wording_without_metadata_is_the_same_dead_end():
    error = _RouteError(
        {
            'error': {
                'message': (
                    '0 endpoints out of 1 requested are available matching your guardrail restrictions and data policy'
                )
            }
        }
    )

    exclusion = provider_route_errors.provider_route_exclusion(error)

    assert exclusion is not None
    assert exclusion.reason == provider_route_errors.GUARDRAIL_ROUTE_REASON


@pytest.mark.parametrize(
    'error',
    [
        _RouteError({'error': {'message': 'model not found', 'code': 'model_not_found'}}),
        _RouteError(_zdr_route_404().body, status_code=400),
        _RouteError({'detail': 'Not Found'}),
        RuntimeError('boom'),
    ],
)
def test_other_failures_are_not_route_exclusions(error):
    assert provider_route_errors.provider_route_exclusion(error) is None


def test_reroute_model_copy_moves_only_the_openrouter_lane():
    class ChatModel:
        model_name = OPENROUTER_MODEL
        openai_api_base = provider_route_errors.OPENROUTER_BASE_URL

        def __init__(self):
            self.updates = None

        def model_copy(self, update):
            clone = ChatModel()
            clone.model_name = update['model_name']
            clone.openai_api_base = self.openai_api_base
            clone.updates = update
            return clone

    fallback = provider_route_errors.zdr_eligible_notes_model(ChatModel())

    assert fallback is not None
    assert fallback.model_name == BYOK_OPENROUTER_ZDR_NOTES_MODEL
    assert fallback.openai_api_base == provider_route_errors.OPENROUTER_BASE_URL
    # The reroute is bounded: the fallback model does not reroute again.
    assert provider_route_errors.zdr_eligible_notes_model(fallback) is None


def test_reroute_model_copy_leaves_other_lanes_alone():
    class ManagedModel:
        model_name = 'gpt-6-luna'
        openai_api_base = 'https://llm-gateway.example/v1'
        model_copy_calls = 0

        def model_copy(self, update):
            self.model_copy_calls += 1
            return self

    model = ManagedModel()

    assert provider_route_errors.zdr_eligible_notes_model(model) is None
    assert model.model_copy_calls == 0


def test_notes_invocation_reroutes_once_and_reports_recovery(monkeypatch):
    records = []
    monkeypatch.setattr('utils.observability.fallback.record_fallback', lambda **kwargs: records.append(kwargs))
    model = _ByokNotesModel([_zdr_route_404(), _NOTES_JSON])

    reply = asyncio.run(provider_route_errors.invoke_notes_model_with_route_fallback(model, [{'role': 'user'}]))

    assert reply.content == _NOTES_JSON
    assert model.calls == [OPENROUTER_MODEL, BYOK_OPENROUTER_ZDR_NOTES_MODEL]
    assert [(record['component'], record['reason'], record['outcome']) for record in records] == [
        ('conversation_notes', 'provider_route_excluded', 'recovered')
    ]


def test_notes_invocation_raises_when_the_reroute_also_fails(monkeypatch):
    records = []
    monkeypatch.setattr('utils.observability.fallback.record_fallback', lambda **kwargs: records.append(kwargs))
    failure = _zdr_route_404()
    model = _ByokNotesModel([failure, _zdr_route_404()])

    with pytest.raises(_RouteError):
        asyncio.run(provider_route_errors.invoke_notes_model_with_route_fallback(model, [{'role': 'user'}]))

    assert model.calls == [OPENROUTER_MODEL, BYOK_OPENROUTER_ZDR_NOTES_MODEL]
    assert [(record['reason'], record['outcome']) for record in records] == [('provider_route_excluded', 'exhausted')]


def test_notes_invocation_does_not_retry_an_unrelated_failure(monkeypatch):
    records = []
    monkeypatch.setattr('utils.observability.fallback.record_fallback', lambda **kwargs: records.append(kwargs))
    model = _ByokNotesModel([_RouteError({'error': {'message': 'model not found'}})])

    with pytest.raises(_RouteError):
        asyncio.run(provider_route_errors.invoke_notes_model_with_route_fallback(model, [{'role': 'user'}]))

    assert model.calls == [OPENROUTER_MODEL]
    assert records == []


@pytest.fixture(autouse=True)
def _passthrough_notes_transport(monkeypatch):
    """Fake models aren't provider clients; skip the real transport isolation."""

    @asynccontextmanager
    async def _passthrough(model):
        if not hasattr(model, 'ainvoke'):

            async def ainvoke(messages, *args, **kwargs):
                return model.invoke(messages)

            model.ainvoke = ainvoke
        yield model

    monkeypatch.setattr(
        __import__('utils.llm.conversation_processing', fromlist=['isolated_notes_model']),
        'isolated_notes_model',
        _passthrough,
    )


@pytest.fixture(scope='module', autouse=True)
def _shaped_notes_enabled():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
        # Pin the one-shot lane: this module tests the reroute, not agent eligibility.
        patch.setenv('CONVERSATION_NOTES_AGENT_ENABLED', 'false')
        yield


@pytest.fixture(scope='module', autouse=True)
def isolated_imports():
    with stub_modules({}):
        import utils.llm.conversation_processing  # noqa: F401
        import utils.llm.conversation_prompt_prefix  # noqa: F401
        import utils.llm.working_observations  # noqa: F401

        yield


def _prefix():
    from utils.llm.conversation_prompt_context import build_conversation_prompt_prefix

    transcript = '\n\n'.join(
        [f'[s{i} {i % 2}] Mem0 HSM GPT store catalog revoke Greg Leaf Discord September 8' for i in range(100)]
    )
    return build_conversation_prompt_prefix(
        uid='uid-notes',
        conversation_id='conv-zdr',
        transcript=transcript,
        started_at=datetime(2026, 8, 18, 14, 0, tzinfo=timezone.utc),
        timezone_name='America/New_York',
        language_code='en',
        speaker_map={0: 'David', 1: None},
        transcript_segment_ids=[f's{i}' for i in range(100)],
    )


def test_notes_step_completes_on_the_zdr_eligible_route(monkeypatch):
    from utils.llm import conversation_processing

    records = []
    monkeypatch.setattr('utils.observability.fallback.record_fallback', lambda **kwargs: records.append(kwargs))
    model = _ByokNotesModel([_zdr_route_404(), _NOTES_JSON])
    monkeypatch.setattr(conversation_processing, 'get_llm', lambda _feature, **kwargs: model)

    result = conversation_processing.get_conversation_notes(
        _prefix(),
        started_at=datetime(2026, 8, 18, 14, 0, tzinfo=timezone.utc),
        language_code='en',
        output_language_code='en',
        tz='America/New_York',
        task_intelligence_capture=True,
    )

    assert isinstance(result, Structured)
    assert result.title == 'ZDR Route Retry'
    assert model.calls == [OPENROUTER_MODEL, BYOK_OPENROUTER_ZDR_NOTES_MODEL]
    assert 'provider_route_excluded' in [record['reason'] for record in records]


def test_zdr_reroute_recovery_suppresses_false_alarm_byok_notification_and_exhausted_notifies(monkeypatch):
    from unittest.mock import MagicMock

    from utils.byok import set_byok_uid, set_validated_byok_keys
    from utils.llm import byok_errors

    class _CallbackByokModel(_ByokNotesModel):
        def model_copy(self, update):
            clone = _CallbackByokModel(self._replies)
            clone.model_name = update.get('model_name', self.model_name)
            clone.calls = self.calls
            return clone

        async def ainvoke(self, messages):
            self.calls.append(self.model_name)
            reply = self._replies.pop(0)
            if isinstance(reply, Exception):
                byok_errors.handle_llm_error(reply, 'openrouter', feature='conv_structure', model=self.model_name)
                raise reply
            return SimpleNamespace(content=reply)

    notify = MagicMock()
    monkeypatch.setattr(byok_errors, '_send_byok_llm_error_notification', notify)
    monkeypatch.setattr('utils.observability.fallback.record_fallback', lambda **_kwargs: None)
    set_validated_byok_keys({'openrouter': 'sk-or-byok-zdr'}, 'uid-zdr')
    try:
        recovered = _CallbackByokModel([_zdr_route_404(), _NOTES_JSON])
        reply = asyncio.run(provider_route_errors.invoke_notes_model_with_route_fallback(recovered, [{'role': 'user'}]))
        assert reply.content == _NOTES_JSON
        assert not provider_route_errors.openrouter_route_reroute_pending()
        notify.assert_not_called()

        workspace_404 = _RouteError(
            {
                'error': {
                    'message': 'No endpoints found that can be served by your own provider keys. '
                    'This workspace is restricted to BYOK capacity.',
                    'code': 404,
                    'metadata': {'failed_routing_step': 'Add BYOK Endpoints'},
                }
            }
        )
        non_zdr = _CallbackByokModel([workspace_404])
        with pytest.raises(_RouteError):
            asyncio.run(provider_route_errors.invoke_notes_model_with_route_fallback(non_zdr, [{'role': 'user'}]))
        assert not provider_route_errors.openrouter_route_reroute_pending()
        notify.assert_called_once_with('uid-zdr', 'openrouter', 'permission')
        notify.reset_mock()

        exhausted = _CallbackByokModel([_zdr_route_404(), _zdr_route_404()])
        with pytest.raises(_RouteError):
            asyncio.run(provider_route_errors.invoke_notes_model_with_route_fallback(exhausted, [{'role': 'user'}]))
        assert not provider_route_errors.openrouter_route_reroute_pending()
        notify.assert_called_once_with('uid-zdr', 'openrouter', 'permission')
    finally:
        set_validated_byok_keys({}, 'uid-zdr')
        set_byok_uid(None)
