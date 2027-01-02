"""Shaped app/channel execution with bounded, cacheable context assembly."""

import asyncio
import json
import logging
from dataclasses import replace
from typing import Any, Optional

from prometheus_client import Counter

from utils.chat_followup import split_followup_tail
from utils.executors import db_executor, run_blocking
from utils.retrieval.tools import conversation_tools
from utils.messaging.projection import surface_runtime
from utils.observability.fallback import record_fallback
from utils.observability.reasons import ChatBudgetSynthesisReason, ReasonFamily, reason_label
from utils.llm.shaped_agent import LoopResult, Turn
from utils.llm.prompt_cache import chat_cache_options, has_cacheable_prefix, model_supports_explicit_cache
from utils.retrieval.chat_mount import chat_request_messages
from utils.retrieval.turn_refs import initialize_turn_refs, register_record_ref
from utils.retrieval.transcript_recall import (
    SOURCE_CONVERSATIONS,
    UNVERIFIED_TRANSCRIPT_ANSWER,
    begin_transcript_recall,
    count_answer_after_miss,
    literal_miss,
    not_found_answer,
    transcript_recall_unverified,
)

logger = logging.getLogger(__name__)

TURN_BUDGET_SYNTHESIS_TIMEOUT_SECONDS = 25.0
BUDGET_SYNTHESIS_MAX_COMPLETION_TOKENS = 2048
BUDGET_SYNTHESIS_INSTRUCTION = (
    'You have reached the tool and turn limit for this reply. Do not call any more tools. '
    'Synthesize a helpful, accurate, concise final answer for the user using only the evidence '
    'and tool results already gathered above. If some requested information could not be fetched '
    'within the limit, state that clearly without guessing.'
)
# Ends the final answer just inside the stream's own deadline, so its outcome is still recorded.
DEADLINE_SYNTHESIS_MARGIN_SECONDS = 1.0
DEADLINE_SYNTHESIS_INSTRUCTION = (
    'You have run out of time for this reply. Do not call any more tools. '
    'Write a short, accurate final answer for the user using only the evidence and tool results '
    'already gathered above, and say briefly that you ran out of time before checking everything. '
    'Do not guess at what is missing. If the user asked for a change and no result above confirms it, '
    'say you could not confirm whether it went through.'
)
SHAPED_CHAT_BUDGET_SYNTHESIS_TOTAL = Counter(
    'omi_chat_budget_synthesis_total',
    'Bounded final-response synthesis attempts after shaped chat agent budget exhaustion',
    ['reason', 'outcome'],
)


class _ShapedToolsStopped(Exception):
    pass


def _gathered_results(turn_rows: list) -> bool:
    """Whether a tool returned something this turn other than an error."""
    return any(
        row.get('role') == 'tool' and not str(row.get('content')).lstrip().lower().startswith('error')
        for row in turn_rows
    )


async def hydrate_attachment(configurable: dict) -> str:
    """Resolve once per turn, before any tools can use the private search permission."""
    target = (configurable.get('chat_scope') or {}).get('conversation_id')
    if not target:
        return ''
    refs = configurable.get('turn_refs') or initialize_turn_refs(configurable)
    refs.seen.discard(('conversations', target))
    refs.seen.discard((SOURCE_CONVERSATIONS, target))
    configurable['verified_attachment'] = None
    runtime = surface_runtime.get()
    if configurable.get('public_shared_conversation_chat') or (runtime and runtime.surface != 'app'):
        return ''
    try:
        attachment = await run_blocking(db_executor, conversation_tools.load_attached_conversation, configurable)
    except Exception as error:
        record_fallback(
            component='agent_tools',
            from_mode='attached_conversation',
            to_mode='attachment_unavailable',
            reason='timeout' if isinstance(error, TimeoutError) else 'other',
            outcome='degraded',
            log=logger,
        )
        return ''
    if attachment:
        configurable['verified_attachment'] = (configurable['user_id'], target)
        register_record_ref(configurable, 'conversations', target)
        # The attachment ref alone identifies a target. A successful read also supplies evidence
        # subject to the same removed-text checks as other sources after a literal search miss.
        register_record_ref(configurable, SOURCE_CONVERSATIONS, target)
    return attachment


async def run_shaped_chat_stream(
    system_prompt,
    messages,
    tool_schemas,
    tool_registry,
    callback,
    full_response,
    safety_guard,
    configurable,
    *,
    shadow=False,
) -> Optional[str]:
    from utils.retrieval import agentic as a
    from utils.messaging.context import prepare as prepare_context, assemble, schedule_refresh, degraded, take_prepared

    if 'turn_refs' not in configurable:
        initialize_turn_refs(configurable)
    mount = a.chat_mount(tool_schemas, deadline_seconds=a.AGENT_STREAM_MAX_DURATION_SECONDS)
    runtime = surface_runtime.get()
    if runtime is not None:
        mount = replace(mount, skills=(*mount.skills, runtime.skill))
    base_model = a.get_llm('chat_agent', streaming=True)
    cache_enabled = a.gpt56_explicit_cache_enabled() and model_supports_explicit_cache(base_model)
    options = chat_cache_options() if cache_enabled else None
    cache_enabled = cache_enabled and options is not None
    attachment = await hydrate_attachment(configurable)
    # Keep two markers at most: the shared mount, then either history or the attachment.
    cache_attachment = cache_enabled and has_cacheable_prefix(attachment)
    context = {'summary': '', 'digest': ''}
    if not shadow:
        try:
            prepared = await take_prepared(configurable['user_id'], configurable.get('chat_session_id'))
            if prepared is None:
                prepared = await prepare_context(
                    configurable['user_id'],
                    configurable.get('chat_session_id'),
                    configurable.get('context_message_ids', ()),
                )
            context = prepared
        except Exception as error:
            degraded(error)

    def request_messages(rows, summary, digest):
        assembled = assemble(
            rows,
            runtime=runtime,
            timezone_name=configurable.get('user_timezone'),
            request_context={
                'selected_app': configurable.get('shaped_selected_app'),
            },
            summary=summary,
            digest=digest,
            explicit_cache=cache_enabled and not cache_attachment,
            stable_prefix=mount.prefix() + json.dumps(list(mount.tools), default=str),
        )
        return chat_request_messages(assembled, configurable, attachment=attachment, cache_attachment=cache_attachment)

    evidence = request_messages(messages, context['summary'], context['digest'])
    current_turn = len(mount.messages(evidence, explicit_cache=cache_enabled))

    def live_history(history):
        """After a literal miss, drop earlier answers and their summaries: they can quote deleted records."""
        if not literal_miss(configurable):
            return history
        questions = request_messages([m for m in messages if m.get('role') != 'assistant'], '', '')
        return [*mount.messages(questions, explicit_cache=cache_enabled), *history[current_turn:]]

    surface = runtime.channel if runtime is not None and runtime.channel else 'app'
    usage_token = a.set_usage_context(
        configurable['user_id'],
        'chat_agent',
        surface=surface,
        turn_id=configurable.get('thread_id') or (runtime.turn_id if runtime else None),
    )
    try:
        params: dict[str, Any] = {'tools': list(mount.tools), 'tool_choice': 'auto', 'max_completion_tokens': 8192}
        if cache_enabled:
            params['extra_body'] = {'prompt_cache_options': options}
        model = base_model.bind(**params)
        last_history: list[Any] = []
        loop_started_at = asyncio.get_running_loop().time()
        deadline_at = configurable.get('stream_deadline_at', loop_started_at + a.AGENT_STREAM_MAX_DURATION_SECONDS)
        # Off until there is something to answer from; then it stops the loop while a final answer still fits.
        gathering = asyncio.timeout(None)

        async def model_turn(shape, history):
            nonlocal last_history
            last_history = list(history)
            if not shadow and not full_response and _gathered_results(history[current_turn:]):
                gathering.reschedule(deadline_at - TURN_BUDGET_SYNTHESIS_TIMEOUT_SECONDS)
            history = live_history(history)
            chunks, text_parts = [], []
            # A later chunk can request transcript evidence even if text arrived first.
            # run_loop may stop before execute_tools, so guard both output paths here.
            async for chunk in model.astream(history):
                chunks.append(chunk)
                text = a.openai_content_text(getattr(chunk, 'content', ''))
                if text:
                    text_parts.append(text)
            calls = a.openai_tool_calls(chunks)
            if any(
                call['name'] == 'search_conversations_tool' and call['input'].get('transcript_query') is not None
                for call in calls
            ):
                begin_transcript_recall(configurable)
            if await transcript_recall_unverified(configurable):
                if calls:
                    text_parts = []
                elif shadow:
                    text_parts = [UNVERIFIED_TRANSCRIPT_ANSWER]
                else:
                    text_parts = [await not_found_answer(base_model, configurable, a.openai_content_text)]
            elif text_parts and not calls and not shadow:
                count_answer_after_miss(configurable)
            if text_parts:
                gathering.reschedule(None)
            if text_parts and full_response:
                await a.put_answer_text(callback, full_response, '\n\n')
            for text in text_parts:
                await a.put_answer_text(callback, full_response, text)
            assistant = {
                'role': 'assistant',
                'content': ''.join(text_parts),
                'tool_calls': [
                    {
                        'id': call['id'],
                        'type': 'function',
                        'function': {'name': call['name'], 'arguments': json.dumps(call['input'])},
                    }
                    for call in calls
                ],
            }
            return Turn(value=''.join(text_parts), tool_calls=tuple(calls), messages=(assistant,))

        async def execute_tools(calls):
            if shadow:
                # All shadow tool effects, including device callbacks and read-side
                # persistence, are simulated. No user-owned config is mutated.
                return [
                    {
                        'role': 'tool',
                        'tool_call_id': call['id'],
                        'content': 'Shadow evaluation: tool execution suppressed.',
                    }
                    for call in calls
                ]
            results = await a.execute_independent_tool_calls(
                list(calls),
                name_of=lambda c: c['name'],
                input_of=lambda c: c['input'],
                id_of=lambda c: c['id'],
                tool_registry=tool_registry,
                configurable=configurable,
                safety_guard=safety_guard,
                callback=callback,
                full_response=full_response,
                result_factory=lambda c, result: {'role': 'tool', 'tool_call_id': c['id'], 'content': result},
            )
            if results is None:
                raise _ShapedToolsStopped
            return results

        async def synthesize_bounded_final_answer(reason: str, turns: int, tool_calls: int, remaining: float) -> bool:
            timeout = min(remaining, TURN_BUDGET_SYNTHESIS_TIMEOUT_SECONDS)
            if timeout < 1.0 or not last_history:
                SHAPED_CHAT_BUDGET_SYNTHESIS_TOTAL.labels(
                    reason=reason_label(ReasonFamily.CHAT_BUDGET_SYNTHESIS, reason, ChatBudgetSynthesisReason),
                    outcome='deadline',
                ).inc()
                return False
            synth_params: dict[str, Any] = {'max_completion_tokens': BUDGET_SYNTHESIS_MAX_COMPLETION_TOKENS}
            if mount.tools:
                synth_params['tools'] = list(mount.tools)
                synth_params['tool_choice'] = 'none'
            if cache_enabled:
                synth_params['extra_body'] = {'prompt_cache_options': options}
            synth_model = base_model.bind(**synth_params)
            synthesis_history = [
                *live_history(last_history),
                {
                    'role': 'system',
                    'content': (
                        DEADLINE_SYNTHESIS_INSTRUCTION if reason == 'deadline' else BUDGET_SYNTHESIS_INSTRUCTION
                    ),
                },
            ]
            hold_unverified_recall = await transcript_recall_unverified(configurable)
            synth_parts: list[str] = []
            try:
                async with asyncio.timeout(timeout):
                    async for chunk in synth_model.astream(synthesis_history):
                        text = a.openai_content_text(getattr(chunk, 'content', ''))
                        if text:
                            synth_parts.append(text)
            except TimeoutError:
                logger.warning('Chat agent budget synthesis timed out reason=%s turns=%d', reason, turns)
                SHAPED_CHAT_BUDGET_SYNTHESIS_TOTAL.labels(
                    reason=reason_label(ReasonFamily.CHAT_BUDGET_SYNTHESIS, reason, ChatBudgetSynthesisReason),
                    outcome='timeout',
                ).inc()
                return False
            except Exception as synth_error:
                logger.warning(
                    'Chat agent budget synthesis failed reason=%s error_type=%s',
                    reason,
                    type(synth_error).__name__,
                )
                SHAPED_CHAT_BUDGET_SYNTHESIS_TOTAL.labels(
                    reason=reason_label(ReasonFamily.CHAT_BUDGET_SYNTHESIS, reason, ChatBudgetSynthesisReason),
                    outcome='error',
                ).inc()
                return False
            synthesized = ''.join(synth_parts)
            if not synthesized.strip():
                SHAPED_CHAT_BUDGET_SYNTHESIS_TOTAL.labels(
                    reason=reason_label(ReasonFamily.CHAT_BUDGET_SYNTHESIS, reason, ChatBudgetSynthesisReason),
                    outcome='empty',
                ).inc()
                return False
            # Strip any prior follow-up marker tail so appended synthesis is not swallowed.
            if full_response:
                prior_answer, prior_followup = split_followup_tail(''.join(full_response))
                if prior_followup is not None:
                    full_response[:] = [prior_answer] if prior_answer else []
            if hold_unverified_recall:
                synthesized = await not_found_answer(base_model, configurable, a.openai_content_text)
            else:
                count_answer_after_miss(configurable)
            prefix = '\n\n' if full_response else ''
            await a.put_answer_text(callback, full_response, prefix + synthesized)
            SHAPED_CHAT_BUDGET_SYNTHESIS_TOTAL.labels(
                reason=reason_label(ReasonFamily.CHAT_BUDGET_SYNTHESIS, reason, ChatBudgetSynthesisReason),
                outcome='synthesized',
            ).inc()
            logger.warning(
                'Chat agent reached %s; synthesized bounded final answer turns=%d tool_calls=%d',
                reason,
                turns,
                tool_calls,
            )
            return True

        try:
            async with gathering:
                result = await a.run_loop(mount, evidence, model_turn, execute_tools, explicit_cache=cache_enabled)
        except TimeoutError:
            if not gathering.expired():
                raise
            rows = last_history[current_turn:]
            turns = sum(row['role'] == 'assistant' for row in rows)
            result = LoopResult(None, 'deadline', turns, sum(row['role'] == 'tool' for row in rows))
        if result.reason == 'deadline':
            remaining = deadline_at - DEADLINE_SYNTHESIS_MARGIN_SECONDS - asyncio.get_running_loop().time()
            if await synthesize_bounded_final_answer('deadline', result.turns, result.tool_calls, remaining):
                return await a.end_with_answer_guarantee(callback, full_response, 'shaped')
            await callback.end()
            return 'idle_timeout'
        if result.reason in ('turn_budget', 'tool_budget') and not shadow:
            remaining = max(
                0.0, a.AGENT_STREAM_MAX_DURATION_SECONDS - (asyncio.get_running_loop().time() - loop_started_at)
            )
            if await synthesize_bounded_final_answer(result.reason, result.turns, result.tool_calls, remaining):
                return await a.end_with_answer_guarantee(callback, full_response, 'shaped')
        if result.reason != 'stopped':
            await a.end_with_answer_guarantee(callback, full_response, 'shaped')
            return result.reason
        return await a.end_with_answer_guarantee(callback, full_response, 'shaped')
    except _ShapedToolsStopped:
        return 'tool_safety_stop'
    except TimeoutError:
        raise
    except Exception as error:
        if shadow:
            logger.warning('Shaped chat shadow failed error_type=%s', type(error).__name__)
            return 'shadow_failure'
        await a.handle_llm_error_async(error, 'openai', feature='chat_agent', model='omi:auto:chat-agent')
        await a.put_outcome_text(callback, full_response, a.AGENT_STREAM_FAILURE_MESSAGE)
        await callback.end()
        return f'provider_{type(error).__name__}'
    finally:
        a.reset_usage_context(usage_token)
        if not shadow:
            schedule_refresh(
                configurable['user_id'],
                configurable.get('chat_session_id'),
                configurable.get('context_message_ids', ()),
            )
