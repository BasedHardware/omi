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
from utils.llm.output_language import (
    MAX_FOREIGN_SCRIPT_SHARE,
    MIN_SCRIPT_LETTERS,
    script_counts,
    script_mismatch,
)
from utils.llm.shaped_agent import Budget, Mount, Turn, run_loop
from utils.llm.shaped_notes_transport import isolated_notes_model
from utils.observability.fallback import record_fallback
from utils.other.request_deadline import request_deadline_absolute

logger = logging.getLogger(__name__)

NOTES_LANGUAGE_RETRY_ENV = 'CONVERSATION_NOTES_LANGUAGE_RETRY_ENABLED'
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


_PROSE_KEYS = frozenset(
    {
        'title',
        'overview',
        'gist',
        'heading',
        'body_markdown',
        'description',
        'context',
        'role',
        'evidence',
        'text',
        'what',
        'statement',
    }
)


def _collect_prose(value: Any, parts: list[str], *, key: str | None = None) -> None:
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            _collect_prose(child_value, parts, key=child_key)
    elif isinstance(value, list):
        for item in value:
            _collect_prose(item, parts, key=key)
    elif key in _PROSE_KEYS and isinstance(value, str) and value.strip():
        parts.append(value)


def _visible_text(notes: Any) -> str:
    parts: list[str] = []
    _collect_prose(notes.model_dump(mode='json'), parts)
    return '\n'.join(parts)


def _mismatch(notes: Any, language: str) -> bool:
    return script_mismatch(_visible_text(notes), language)


def _dump_preserved(orig: Any, rew: Any, *, key: str | None = None) -> bool:
    """Every non-prose value must match verbatim and every non-empty prose field must stay non-empty."""
    if isinstance(orig, dict):
        if not isinstance(rew, dict) or orig.keys() != rew.keys():
            return False
        return all(_dump_preserved(orig[k], rew[k], key=k) for k in orig)
    if isinstance(orig, list):
        if not isinstance(rew, list) or len(orig) != len(rew):
            return False
        return all(_dump_preserved(o, r, key=key) for o, r in zip(orig, rew))
    if key in _PROSE_KEYS and isinstance(orig, str):
        if not isinstance(rew, str):
            return False
        return bool(rew.strip()) if orig.strip() else not rew.strip()
    return type(orig) is type(rew) and orig == rew


def _structure_preserved(orig: Any, rew: Any) -> bool:
    """Every non-prose key/field and non-empty prose field in ``orig`` must survive in ``rew``."""
    return _dump_preserved(orig.model_dump(mode='json'), rew.model_dump(mode='json'))


def _rewrite_accepted(orig: Any, rew: Any, language: str) -> bool:
    """Accept only when every structural field survived and the rewrite has at least as many target-script letters."""
    if not _structure_preserved(orig, rew) or _mismatch(rew, language):
        return False
    orig_letters, _ = script_counts(_visible_text(orig))
    rew_letters, rew_foreign = script_counts(_visible_text(rew))
    if rew_letters < max(MIN_SCRIPT_LETTERS, orig_letters):
        return False
    return rew_foreign <= MAX_FOREIGN_SCRIPT_SHARE * rew_letters


def _deadline_seconds() -> float:
    """The seconds the rewrite may take; 0 when the caller's own budget leaves no room for it."""
    if request_deadline_absolute() is not None or recap_telemetry.active():
        return 0.0
    deadline = pass_budget.deadline()
    left = REPAIR_DEADLINE_SECONDS if deadline is None else deadline - monotonic() - PASS_RESERVE_SECONDS
    return max(0.0, min(REPAIR_DEADLINE_SECONDS, left))


def repaired_notes_steps(notes: Any, *, language: str, model: Any, parse: Callable[[str], Any]) -> Steps[Any]:
    """``notes`` in ``language``: rewritten once when their script says they are not, else unchanged."""
    if not _mismatch(notes, language) or not default_on(NOTES_LANGUAGE_RETRY_ENV):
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
            if not await v3_models.admit_language_rewrite():
                raise TimeoutError('no remaining notes request for a language rewrite')
            return await v3_models.within_notes_admission(invoke)

        reply = yield AsyncStep(
            admitted, run_sync=lambda: v3_models.dispatch_notes_model(lambda: asyncio.run(admitted()))
        )
        rewritten = type(notes).model_validate(reply.value)
        if _rewrite_accepted(notes, rewritten, language):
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
