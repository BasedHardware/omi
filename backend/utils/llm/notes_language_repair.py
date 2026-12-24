"""One bounded rewrite of one-shot notes the model wrote in the wrong script.

The notes prompt names ``response_language`` and the model rarely ignores it: one English card was stored with a
Chinese summary, and nothing read the output. ``output_language.script_mismatch`` finds such notes with no model
call; ``repaired_notes_steps`` then asks once for the same JSON in the right language. Any failure, a second mismatch
or a changed structure keeps the first notes. Kill switch: ``CONVERSATION_NOTES_LANGUAGE_RETRY_ENABLED``.
"""

import asyncio
import json
import logging
from time import monotonic
from typing import Any, Callable

from config.refactor_modes import default_on
from utils.conversations.processing_steps import AsyncStep, Steps
from utils.conversations.v3 import models as v3_models, pass_budget, recap_telemetry
from utils.llm.notes_effort import bind_notes_effort
from utils.llm.notes_observability import current_run
from utils.llm.notes_refactor_metrics import result as record_result
from utils.llm.output_language import script_mismatch
from utils.llm.shaped_agent import Budget, Mount, Turn, run_loop
from utils.llm.shaped_notes_transport import isolated_notes_model
from utils.observability.fallback import record_fallback
from utils.other.request_deadline import request_deadline_absolute

logger = logging.getLogger(__name__)

REPAIR_DEADLINE_SECONDS = 25.0
# Left in a builder pass after the rewrite, to store the notes it already has.
PASS_RESERVE_SECONDS = 10.0
_INSTRUCTIONS = (
    'You rewrite one JSON notes object in its output_language. Translate every visible string. Keep every fact, '
    'name, number, date and id, the JSON keys, and the number and order of list items exactly as they are. '
    'Return only the inner notes JSON object (never wrap it in an outer object).'
)


def _unwrap_notes(raw: str) -> str:
    """Accept a bare notes JSON object or one echoed inside our ``{"output_language", "notes"}`` wrapper."""
    text = raw.strip()
    if text.startswith('```'):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith('```'):
            text = '\n'.join(lines[1:-1]).strip()
    try:
        decoded = json.loads(text)
    except (TypeError, ValueError):
        return raw
    if isinstance(decoded, dict) and isinstance(decoded.get('notes'), dict) and 'overview' not in decoded:
        return json.dumps(decoded['notes'], ensure_ascii=False)
    return raw


def _mismatch(notes: Any, language: str) -> bool:
    prose = [notes.title, notes.overview]
    prose.extend(f'{section.heading}\n{section.body_markdown}' for section in notes.sections)
    return script_mismatch('\n'.join(filter(None, prose)), language)


def _shape(notes: Any) -> list[Any]:
    """What a change of language never changes: the items of each list, their sources and their times."""
    fields = ('source_segment_ids', 'due_at', 'start')
    return [
        [[getattr(item, field, None) for field in fields] for item in items or ()]
        for items in (notes.sections, notes.action_items, notes.events)
    ]


def _deadline_seconds() -> float:
    """The seconds the rewrite may take; 0 when the caller's own budget leaves no room for it."""
    if request_deadline_absolute() is not None or recap_telemetry.active():
        return 0.0
    deadline = pass_budget.deadline()
    left = REPAIR_DEADLINE_SECONDS if deadline is None else deadline - monotonic() - PASS_RESERVE_SECONDS
    return max(0.0, min(REPAIR_DEADLINE_SECONDS, left))


def repaired_notes_steps(notes: Any, *, language: str, model: Any, parse: Callable[[str], Any]) -> Steps[Any]:
    """``notes`` in ``language``: rewritten once when their script says they are not, else unchanged."""
    if not _mismatch(notes, language) or not default_on('CONVERSATION_NOTES_LANGUAGE_RETRY_ENABLED'):
        return notes
    run = current_run()
    if run is not None:
        run.violations.add('output_language')
    outcome = 'error'
    try:
        seconds = _deadline_seconds()
        if seconds <= 0:
            raise TimeoutError('no budget left for the notes language rewrite')
        # The first notes already streamed to the reader; the rewrite arrives with the finished ones.
        client = v3_models.notes_client(stream=False) if v3_models.active() else model
        if client is None:
            raise RuntimeError('notes client unavailable for language rewrite')
        packet = json.dumps({'output_language': language, 'notes': notes.model_dump(mode='json')}, ensure_ascii=False)

        async def invoke():
            async with isolated_notes_model(client) as isolated:
                call_model = bind_notes_effort(isolated, 'low') if v3_models.active() else isolated

                async def model_turn(shape: Mount, messages: list[Any]) -> Turn:
                    content = getattr(await call_model.ainvoke(messages), 'content', '')
                    if isinstance(content, list):
                        content = ''.join(p.get('text', '') if isinstance(p, dict) else str(p) for p in content)
                    return Turn(value=parse(_unwrap_notes(str(content))))

                mount = Mount(instructions=_INSTRUCTIONS, budget=Budget(turns=1, deadline_seconds=seconds))
                return await run_loop(mount, [{'role': 'user', 'content': packet}], model_turn)

        async def admitted():
            return await v3_models.within_notes_admission(invoke)

        reply = yield AsyncStep(
            admitted, run_sync=lambda: v3_models.dispatch_notes_model(lambda: asyncio.run(admitted()))
        )
        rewritten = type(notes).model_validate(reply.value)
        if _shape(rewritten) == _shape(notes) and not _mismatch(rewritten, language):
            record_result('output_language', 'repaired')
            return rewritten
        outcome = 'accepted_with_problems'
    except Exception as error:  # the notes already written are worth more than their language
        logger.warning('event=notes_language_repair outcome=error exception_type=%s', type(error).__name__)
    record_result('output_language', outcome)
    record_fallback(
        component='conversation_notes',
        from_mode='language_repair',
        to_mode='original_notes',
        reason='local_heal',
        outcome='degraded',
    )
    return notes
