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


def _visible_text(notes: Any) -> str:
    parts = [getattr(notes, 'title', ''), getattr(notes, 'overview', ''), getattr(notes, 'gist', '')]
    for section in getattr(notes, 'sections', None) or ():
        parts.extend((getattr(section, 'heading', ''), getattr(section, 'body_markdown', '')))
    for item in getattr(notes, 'action_items', None) or ():
        parts.append(getattr(item, 'description', ''))
    for event in getattr(notes, 'events', None) or ():
        parts.extend((getattr(event, 'title', ''), getattr(event, 'description', '')))
    for insight in getattr(notes, 'insights', None) or ():
        parts.append(getattr(insight, 'text', ''))
    return '\n'.join(part for part in parts if isinstance(part, str) and part.strip())


def _mismatch(notes: Any, language: str) -> bool:
    return script_mismatch(_visible_text(notes), language)


def _has_text(obj: Any, field: str) -> bool:
    value = getattr(obj, field, None)
    return isinstance(value, str) and bool(value.strip())


def _text_kept(orig: Any, rew: Any, fields: tuple[str, ...]) -> bool:
    return all(not _has_text(orig, field) or _has_text(rew, field) for field in fields)


def _list_preserved(
    orig_items: Any, rew_items: Any, *, exact: tuple[str, ...] = (), text: tuple[str, ...] = ()
) -> bool:
    orig_list, rew_list = list(orig_items or ()), list(rew_items or ())
    if len(orig_list) != len(rew_list):
        return False
    for orig, rew in zip(orig_list, rew_list):
        if any(getattr(orig, f, None) != getattr(rew, f, None) for f in exact):
            return False
        if not _text_kept(orig, rew, text):
            return False
    return True


def _structure_preserved(orig: Any, rew: Any) -> bool:
    """Every non-prose field, list count, source id, timestamp and non-empty text field must survive the rewrite."""
    if any(getattr(orig, f, None) != getattr(rew, f, None) for f in ('category', 'emoji', 'salience', 'meeting_type')):
        return False
    if not _text_kept(orig, rew, ('title', 'overview', 'gist')):
        return False
    if not _list_preserved(
        getattr(orig, 'sections', None),
        getattr(rew, 'sections', None),
        exact=('source_segment_ids', 'kind'),
        text=('heading', 'body_markdown'),
    ):
        return False
    if not _list_preserved(
        getattr(orig, 'action_items', None),
        getattr(rew, 'action_items', None),
        exact=(
            'source_segment_ids',
            'due_at',
            'capture_kind',
            'capture_owner',
            'due_certainty',
            'concrete_deliverable',
            'candidate_action',
            'target_task_id',
            'reminder_intent',
        ),
        text=('description',),
    ):
        return False
    if not _list_preserved(
        getattr(orig, 'events', None),
        getattr(rew, 'events', None),
        exact=('start', 'duration'),
        text=('title', 'description'),
    ):
        return False
    if not _list_preserved(
        getattr(orig, 'participants', None),
        getattr(rew, 'participants', None),
        exact=(
            'name',
            'email',
            'organization',
            'is_ai_agent',
            'alias',
            'speaker_bindings',
            'speaker',
            'source',
            'evidence_kind',
        ),
        text=('role', 'evidence'),
    ):
        return False
    if not _list_preserved(
        getattr(orig, 'insights', None),
        getattr(rew, 'insights', None),
        exact=('kind',),
        text=('text',),
    ):
        return False
    if not _list_preserved(
        getattr(orig, 'quality_flags', None),
        getattr(rew, 'quality_flags', None),
        exact=('field', 'kind'),
        text=('statement',),
    ):
        return False
    for loop_field in ('delegated_by_user', 'commitments_by_others'):
        if not _list_preserved(
            getattr(orig, loop_field, None),
            getattr(rew, loop_field, None),
            exact=('who', 'by_when', 'work_related'),
            text=('what', 'evidence'),
        ):
            return False
    orig_issue = getattr(orig, 'observed_issue_or_blocker', None)
    rew_issue = getattr(rew, 'observed_issue_or_blocker', None)
    if (orig_issue is None) != (rew_issue is None):
        return False
    if orig_issue is not None and (
        any(getattr(orig_issue, f, None) != getattr(rew_issue, f, None) for f in ('kind', 'by_when', 'work_related'))
        or not _text_kept(orig_issue, rew_issue, ('what', 'evidence'))
    ):
        return False
    return True


def _rewrite_accepted(orig: Any, rew: Any, language: str) -> bool:
    """Accept only when every structural field survived and the rewrite has enough target-script letters."""
    if not _structure_preserved(orig, rew) or _mismatch(rew, language):
        return False
    orig_letters, _ = script_counts(_visible_text(orig))
    rew_letters, rew_foreign = script_counts(_visible_text(rew))
    if rew_letters < max(MIN_SCRIPT_LETTERS, orig_letters // 2):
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
