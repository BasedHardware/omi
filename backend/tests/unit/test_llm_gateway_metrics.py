from __future__ import annotations

import logging

import pytest

from llm_gateway.gateway import metrics
from llm_gateway.gateway.config_loader import load_gateway_config
from llm_gateway.gateway.errors import GatewayInvalidRequestError, GatewayProviderRequestRejectedError
from llm_gateway.gateway.schemas import ProviderRejection


class _MetricChild:
    def __init__(self, parent, labels):
        self.parent = parent
        self.labels = labels

    def inc(self):
        self.parent.increments.append(self.labels)

    def observe(self, value):
        self.parent.observations.append((self.labels, value))

    def set(self, value):
        self.parent.values.append((self.labels, value))


class _Metric:
    def __init__(self):
        self.increments: list[dict[str, str]] = []
        self.observations: list[tuple[dict[str, str], float]] = []
        self.values: list[tuple[dict[str, str], float]] = []

    def labels(self, **labels):
        return _MetricChild(self, labels)

    def clear(self):
        self.increments.clear()
        self.observations.clear()
        self.values.clear()


def test_stream_terminal_metric_exposes_bounded_surface_phase_and_byok_source(monkeypatch):
    requests = _Metric()
    latency = _Metric()
    ttfb = _Metric()
    monkeypatch.setattr(metrics, 'REQUESTS_TOTAL', requests)
    monkeypatch.setattr(metrics, 'REQUEST_LATENCY_SECONDS', latency)
    monkeypatch.setattr(metrics, 'STREAM_TTFB_SECONDS', ttfb)

    metrics.observe_route_result(
        metrics.time_request() - 2.0,
        lane_id='omi:auto:chat-agent',
        route_artifact_id='route.chat_agent.model_config.001',
        provider='anthropic',
        model='claude-sonnet-5',
        credential_source='service_forwarded_byok',
        used_lkg=False,
        fallback_used=False,
        fallback_reason=None,
        outcome='error',
        error_class='transport_midstream',
        request_id='936c2c10-c509-41f1-95cf-2162710d5ac8',
        api_surface='anthropic_messages',
        streaming=True,
        phase='midstream',
        ttfb_seconds=0.42,
        budget_source='route_default',
        output_budget='le_128',
        completion_size='le_256',
        finish_reason='length',
    )

    labels = requests.increments[0]
    assert labels['api_surface'] == 'anthropic_messages'
    assert labels['streaming'] == 'true'
    assert labels['phase'] == 'midstream'
    assert labels['route_serving_class'] == 'active'
    assert labels['credential_source'] == 'service_forwarded_byok'
    assert labels['budget_source'] == 'route_default'
    assert labels['output_budget'] == 'le_128'
    assert labels['completion_size'] == 'le_256'
    assert labels['finish_reason'] == 'length'
    assert labels['provider_rejection'] == 'none'
    assert 'request_id' not in labels
    assert labels['upstream_http_status'] == 'none'
    assert latency.observations[0][0] == {key: value for key, value in labels.items() if key != 'upstream_http_status'}
    assert ttfb.observations == [
        (
            {
                'api_surface': 'anthropic_messages',
                'provider': 'anthropic',
                'credential_source': 'service_forwarded_byok',
            },
            0.42,
        )
    ]


def test_observation_failure_warning_is_rate_limited_and_payload_free(monkeypatch, caplog):
    monkeypatch.setattr(metrics, '_last_observation_warning_at', 0.0)

    with caplog.at_level(logging.WARNING, logger=metrics.logger.name):
        metrics.report_observation_failure(api_surface='anthropic_messages', request_id='request-1')
        metrics.report_observation_failure(api_surface='anthropic_messages', request_id='request-2')

    matching = [record.message for record in caplog.records if 'llm_gateway_observation_failed' in record.message]
    assert matching == ['llm_gateway_observation_failed request_id=request-1 surface=anthropic_messages']


def test_terminal_errors_are_warning_logs_with_only_bounded_failure_fields(monkeypatch, caplog):
    requests = _Metric()
    latency = _Metric()
    monkeypatch.setattr(metrics, 'REQUESTS_TOTAL', requests)
    monkeypatch.setattr(metrics, 'REQUEST_LATENCY_SECONDS', latency)

    with caplog.at_level(logging.WARNING, logger=metrics.logger.name):
        metrics.observe_route_result(
            metrics.time_request(),
            lane_id='omi:auto:conv-structure',
            route_artifact_id='route.conv_structure.model_config.001',
            provider='none',
            model='none',
            credential_source='service_forwarded_byok',
            used_lkg=False,
            fallback_used=False,
            fallback_reason='byok_auth',
            outcome='error',
            error_class='credential_failure',
            request_id='936c2c10-c509-41f1-95cf-2162710d5ac8',
            api_surface='openai_chat_completions',
            streaming=False,
            phase='before_output',
        )

    matching = [record.message for record in caplog.records if 'llm_gateway_terminal' in record.message]
    assert matching == [
        'llm_gateway_terminal request_id=936c2c10-c509-41f1-95cf-2162710d5ac8 '
        'surface=openai_chat_completions streaming=false phase=before_output '
        'lane=omi:auto:conv-structure route=route.conv_structure.model_config.001 '
        'provider=none model=none credential_source=service_forwarded_byok outcome=error '
        'error_class=credential_failure route_serving_class=active failure_class=byok_auth '
        'fallback_used=false fallback_from=none fallback_to=none provider_rejection=none '
        'budget_source=none output_budget=none completion_size=unknown finish_reason=unknown ttfb_seconds=none rejection_reason=none '
        'upstream_http_status=none'
    ]


def test_config_info_separates_immutable_build_and_bounded_route_identity(monkeypatch):
    info = _Metric()
    monkeypatch.setattr(metrics, 'GATEWAY_CONFIG_INFO', info)

    config = load_gateway_config(prod_mode=True)
    metrics.observe_gateway_config_identity(config, build_identity='deadbee')

    assert len(info.values) == len(config.lanes) * 2
    for labels, value in info.values:
        assert value == 1
        assert labels['build_identity'] == 'deadbee'
        assert labels['route_role'] in {'active', 'lkg'}
        assert labels['route_artifact_id'].startswith('route.')
        assert labels['artifact_digest'].startswith('sha256:')
        assert set(labels) == {
            'build_identity',
            'lane_id',
            'route_role',
            'route_artifact_id',
            'artifact_digest',
        }

    metrics.observe_gateway_config_identity(config, build_identity='customer/request/secret')
    assert {labels['build_identity'] for labels, _ in info.values} == {'unknown'}


def test_provider_rejection_terminal_identifies_route_target_and_bounds_rejection(monkeypatch, caplog):
    requests = _Metric()
    latency = _Metric()
    monkeypatch.setattr(metrics, 'REQUESTS_TOTAL', requests)
    monkeypatch.setattr(metrics, 'REQUEST_LATENCY_SECONDS', latency)
    error = GatewayProviderRequestRejectedError('provider request failed').with_provider_context(
        provider='openai',
        model='gpt-5.4-nano',
        provider_rejection=ProviderRejection.CONTEXT_LENGTH_EXCEEDED,
    )

    with caplog.at_level(logging.WARNING, logger=metrics.logger.name):
        metrics.observe_error(
            metrics.time_request(),
            lane_id='omi:auto:knowledge-graph',
            route_artifact_id='route.knowledge_graph.model_config.001',
            error=error,
            credential_source='omi_managed',
            request_id='936c2c10-c509-41f1-95cf-2162710d5ac8',
        )

    labels = requests.increments[0]
    assert labels['provider'] == 'openai'
    assert labels['model'] == 'gpt-5.4-nano'
    assert labels['error_class'] == 'provider_request_rejected'
    assert labels['fallback_reason'] == 'provider_invalid_request'
    assert labels['provider_rejection'] == 'context_length_exceeded'

    error.provider_rejection = 'private-customer-value'  # type: ignore[assignment]
    metrics.observe_error(
        metrics.time_request(),
        lane_id='omi:auto:knowledge-graph',
        route_artifact_id='route.knowledge_graph.model_config.001',
        error=error,
        credential_source='omi_managed',
        request_id='936c2c10-c509-41f1-95cf-2162710d5ac8',
    )
    assert requests.increments[1]['provider_rejection'] == 'other_4xx'
    assert 'private-customer-value' not in caplog.text


def test_pre_route_rejection_metric_has_only_bounded_contract_labels(monkeypatch, caplog):
    rejections = _Metric()
    monkeypatch.setattr(metrics, 'REQUEST_REJECTIONS_TOTAL', rejections)

    with caplog.at_level(logging.WARNING, logger=metrics.logger.name):
        metrics.observe_request_rejection(
            api_surface='openai_chat_completions',
            error_class='invalid_request',
            request_id='5d1baae6-c824-4988-adc3-ae82df35cfa5',
        )

    assert rejections.increments == [
        {
            'api_surface': 'openai_chat_completions',
            'error_class': 'invalid_request',
        }
    ]
    assert [record.message for record in caplog.records if 'llm_gateway_request_rejected' in record.message] == [
        'llm_gateway_request_rejected request_id=5d1baae6-c824-4988-adc3-ae82df35cfa5 '
        'surface=openai_chat_completions error_class=invalid_request rejection_reason=unknown'
    ]


@pytest.mark.parametrize(
    'code,param,expected',
    [
        ('proactivity_item', 'PRIVATE', 'proactivity_item'),
        ('proactivity_admission.input_bound', None, 'proactivity_admission.input_bound'),
        ('conversation_cap', 'conversation_cap', 'conversation_cap'),
        ('PRIVATE_SECRET\nforged_log=true', 'messages', 'unknown'),
        ('secret' * 1000, None, 'unknown'),
        (None, 'questions.PRIVATE_SECRET\nforged=true.criteria', 'parameter_questions'),
        (None, 'messages[123].content', 'parameter_messages'),
        (None, 'response_format.json_schema.schema', 'parameter_response_format'),
        (None, 'PRIVATE_SECRET', 'unknown'),
        (None, None, 'unknown'),
    ],
)
def test_invalid_request_terminal_reason_is_closed_bounded_and_payload_free(code, param, expected, caplog):
    error = GatewayInvalidRequestError('PRIVATE_USER_CONTENT_AND_TOKEN', param=param, rejection_reason=code)
    with caplog.at_level(logging.WARNING, logger=metrics.logger.name):
        metrics.observe_error(
            metrics.time_request(),
            lane_id='omi:auto:proactive-notification',
            route_artifact_id='route.proactive_notification.model_config.001',
            error=error,
            credential_source='omi_managed',
            request_id='synthetic',
        )
        metrics.observe_request_rejection(
            api_surface='openai_chat_completions',
            error_class=error.code.value,
            request_id='synthetic',
            error=error,
        )
    assert len(expected) <= metrics.REJECTION_REASON_MAX_LENGTH
    assert caplog.text.count(f'rejection_reason={expected}') == 2
    assert 'PRIVATE' not in caplog.text and 'secret' not in caplog.text and 'forged' not in caplog.text


def test_terminal_defensively_rejects_unrecognized_reason(caplog):
    metrics.observe_route_result(
        metrics.time_request(),
        lane_id='omi:auto:proactive-notification',
        route_artifact_id='route.proactive_notification.model_config.001',
        provider='none',
        model='none',
        credential_source='omi_managed',
        used_lkg=False,
        fallback_used=False,
        fallback_reason=None,
        outcome='error',
        error_class='invalid_request',
        request_id='synthetic',
        api_surface='openai_chat_completions',
        streaming=False,
        phase='before_output',
        rejection_reason='PRIVATE_SECRET\n' * 1000,
    )
    assert 'rejection_reason=unknown' in caplog.text and 'PRIVATE' not in caplog.text


@pytest.mark.parametrize(
    'status,expected',
    [
        (400, '400'),
        (429, '429'),
        (503, '503'),
        (418, '4xx'),
        (None, 'none'),
        (True, 'none'),
        (999, 'none'),
        ('private', 'none'),
    ],
)
def test_request_status_label_is_bounded_and_payload_free(status, expected):
    assert metrics._http_status_label(status) == expected


def test_provider_status_reaches_request_counter_without_histogram_cardinality(monkeypatch):
    requests, latency = _Metric(), _Metric()
    monkeypatch.setattr(metrics, 'REQUESTS_TOTAL', requests)
    monkeypatch.setattr(metrics, 'REQUEST_LATENCY_SECONDS', latency)
    error = GatewayProviderRequestRejectedError('provider request failed').with_provider_context(
        provider='gemini',
        model='gemini-2.5-pro',
        provider_rejection=ProviderRejection.OTHER_4XX,
        upstream_http_status=400,
    )
    metrics.observe_error(
        metrics.time_request(),
        lane_id='omi:auto:desktop-vertex-pro',
        route_artifact_id='synthetic',
        error=error,
        credential_source='omi_managed',
        request_id='synthetic',
    )
    assert requests.increments[0]['upstream_http_status'] == '400'
    assert requests.increments[0]['outcome'] == 'error'
    assert 'upstream_http_status' not in latency.observations[0][0]
