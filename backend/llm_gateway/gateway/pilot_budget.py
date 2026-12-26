"""Require a durable per-attempt hold for priced pilot text requests."""

from __future__ import annotations

import json
from typing import Any, Mapping

from config.selfheal_pilot import PILOT_ID_HEADER
from llm_gateway.gateway.accounting import AccountingContext, AttemptTrace, rate_card_for, selfheal_pilot_fields
from llm_gateway.gateway.accounting_sink import accounting_enabled
from llm_gateway.gateway.errors import GatewayInvalidRequestError
from llm_gateway.gateway.validator import MAX_SYSTEMONE_QUESTIONS, MAX_SYSTEMONE_STATE_CHARS
from utils.executors import db_executor, run_blocking
from utils.selfheal_pilot_accounting import hold_gateway_attempt


def pilot_fields(request: Any, caller: Any) -> dict[str, str]:
    fields = selfheal_pilot_fields(request, caller)
    if PILOT_ID_HEADER in getattr(request, 'headers', {}) and not fields:
        raise GatewayInvalidRequestError('invalid pilot attribution')
    return fields


def dispatch_bound(provider: str, model: str, payload: Mapping[str, Any]) -> int:
    """Bound priced text, embedding, and typed SystemOne requests before dispatch."""
    card = rate_card_for(provider, model)
    if card is None or payload.get('service_tier') not in (None, 'auto', 'default', 'flex'):
        raise GatewayInvalidRequestError('unpriced pilot request')
    if 'input' in payload and 'messages' not in payload:
        inputs = payload['input']
        if not isinstance(inputs, list) or not inputs or not all(isinstance(item, str) for item in inputs):
            raise GatewayInvalidRequestError('pilot requires text embeddings')
        framing = 4096 * len(inputs)
        output = 0
    elif 'state' in payload or 'questions' in payload:
        state = payload.get('state')
        questions = payload.get('questions')
        if (
            set(payload) != {'state', 'questions'}
            or not isinstance(state, str)
            or not state.strip()
            or len(state) > MAX_SYSTEMONE_STATE_CHARS
            or not isinstance(questions, Mapping)
            or not questions
            or len(questions) > MAX_SYSTEMONE_QUESTIONS
        ):
            raise GatewayInvalidRequestError('pilot requires bounded SystemOne input')
        framing = 4096
        output = 0
    else:
        messages = payload.get('messages')
        if (
            not isinstance(messages, list)
            or not 1 <= len(messages) <= 32
            or any(not isinstance(m, dict) or not isinstance(m.get('content'), str) for m in messages)
            or ('max_tokens' in payload and 'max_completion_tokens' in payload)
            or payload.get('tools')
            or payload.get('n', 1) != 1
            or payload.get('modalities')
            or payload.get('web_search_options')
            or payload.get('cached_content')
            or payload.get('prediction')
            or not isinstance(payload.get('system', ''), str)
        ):
            raise GatewayInvalidRequestError('pilot requires bounded text')
        framing = 4096
        output = payload.get('max_completion_tokens', payload.get('max_tokens'))
        if type(output) is not int or output <= 0:
            raise GatewayInvalidRequestError('pilot output limit missing')
    try:
        inputs_bound = len(json.dumps(dict(payload), ensure_ascii=False).encode('utf-8')) + framing
    except (TypeError, ValueError) as exc:
        raise GatewayInvalidRequestError('pilot request is not bounded JSON') from exc
    if ('state' in payload or 'questions' in payload) and any(
        card.effective_rates(size).output_micro_usd_per_million != 0 for size in (0, inputs_bound)
    ):
        raise GatewayInvalidRequestError('unbounded pilot SystemOne output')
    bounds = []
    for rates in (card.effective_rates(0), card.effective_rates(inputs_bound)):
        rate = max(
            rates.input_micro_usd_per_million,
            rates.cached_input_micro_usd_per_million,
            rates.cache_write_micro_usd_per_million or 0,
            rates.cache_write_1h_micro_usd_per_million or 0,
        )
        bounds.append(inputs_bound * rate + output * rates.output_micro_usd_per_million)
    return (max(bounds) + 999_999) // 1_000_000


async def authorize_pilot(trace: AttemptTrace | None, provider: str, model: str, payload: Mapping[str, Any]) -> None:
    if trace is None or trace.pilot_context is None:
        return
    context: AccountingContext = trace.pilot_context
    if (
        not accounting_enabled()
        or not context.user_uid
        or not context.selfheal_pilot_id
        or not context.selfheal_pilot_conversation_id
        or context.payer != 'omi'
    ):
        raise GatewayInvalidRequestError('pilot meter unavailable')
    bound = dispatch_bound(provider, model, payload)
    try:
        await run_blocking(
            db_executor,
            hold_gateway_attempt,
            context.selfheal_pilot_id,
            context.user_uid,
            context.selfheal_pilot_conversation_id,
            context.feature or '',
            f'{context.invocation_id}:{len(trace.attempts) + 1}',
            bound,
        )
    except Exception as exc:
        raise GatewayInvalidRequestError('pilot attempt not authorized') from exc
