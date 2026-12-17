"""Historical-tier (T1+) rows outside the owner's open: keep the transcript, never generate.

Every automatic trigger that reaches ``process_conversation`` for a historical
row (sync append, enrichment wake, recovery, finalization) stores the row as
completed with its deterministic title, or its existing open-time summary, and
no model, memory, task, app, folder, webhook or notification work. Only
:data:`SUMMARY_TRIGGERS` generate, and those stay summary-only.
"""

from __future__ import annotations

import logging
from typing import Any, NamedTuple

from config import held_backlog, historical_tier
from models.conversation import Conversation
from utils.conversations.deterministic_minimum import (
    build_deterministic_minimum_structured,
    fallback_title,
    first_sentence,
    truncate_on_word_boundary,
)
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.projection_payload import omit_null_processing_state, strip_client_processing
from utils.conversations.summary_delivery import present

TERMINAL_NO_DERIVED_EFFECTS_FIELD = 'terminal_no_derived_effects'
BLOCKED_REASON = 'historical_on_open'
# Owner actions on this exact row. Their run is summary-only (process_conversation's
# historical seam); everything else is stored without a model call.
SUMMARY_TRIGGERS = frozenset(
    {
        ProcessingTrigger.HISTORICAL_OPEN,
        ProcessingTrigger.USER_REPROCESS,
        ProcessingTrigger.MERGE,
        ProcessingTrigger.BACKLOG_CHOICE,
    }
)


def held_summary(conversation: Any, trigger: ProcessingTrigger) -> bool:
    """A charged held-backlog attempt: summary-only like this tier, refused before any model call past its bound."""
    if trigger is not ProcessingTrigger.HELD_BACKLOG_SUMMARY:
        return False
    held_backlog.check_transcript(conversation)
    return True


def short_circuits(conversation: Any, trigger: ProcessingTrigger) -> bool:
    return historical_tier.is_historical(conversation) and trigger not in SUMMARY_TRIGGERS


def stamp_batch(row: dict) -> None:
    """Settle automatic work in the same write as the speech. Keep any existing notes or edits."""
    row.update(processing_tier=historical_tier.TIER, terminal_no_derived_effects=True, summary_due_at=None)
    if row.get('idle_backlog'):
        row['idle_backlog'] = None
    row['deferred'] = False
    structured = row.get('structured') or {}
    if row.get('recording') or present(structured):
        return
    row['summary_blocked_reason'] = BLOCKED_REASON
    if not structured.get('title'):
        text = ' '.join(s.get('text') or '' for s in row.get('transcript_segments') or ())
        structured['title'] = truncate_on_word_boundary(first_sentence(text)) or fallback_title(row.get('started_at'))
    if not row.get('user_title'):
        structured['title_provenance'] = historical_tier.TITLE_PROVENANCE
    row['structured'] = structured


def payload(uid: str, conversation: Conversation) -> dict[str, Any]:
    """The model-free persist for an automatic trigger; mutates ``conversation`` to match.

    The caller (``process_conversation``, the lifecycle owner) marks the row completed first.
    """
    if not present(conversation.structured) and not (conversation.structured.title or '').strip():
        conversation.structured = build_deterministic_minimum_structured(conversation, uid=uid, historical=True)
    conversation.deferred = False
    write = omit_null_processing_state(strip_client_processing(conversation.model_dump()))
    write[TERMINAL_NO_DERIVED_EFFECTS_FIELD] = True
    if not present(conversation.structured):
        write['summary_blocked_reason'] = BLOCKED_REASON
    return write


# Explicit grants keep manual actions and newly introduced triggers on the funded path.
_FULL_IDLE_TRIGGERS = frozenset(
    {
        ProcessingTrigger.CAPTURE_END,
        ProcessingTrigger.CLIENT_FINALIZE,
        ProcessingTrigger.SYNC_UPDATE,
        ProcessingTrigger.FIRST_OPEN,
        ProcessingTrigger.SMART_MERGE,
        ProcessingTrigger.CAPTURE_GROUP,
        ProcessingTrigger.SCREEN_EVIDENCE,
        ProcessingTrigger.SERVER_RECOVERY,
    }
)


class IdlePolicy(NamedTuple):
    mode: str = ''
    automatic: bool = False
    opened: bool = False
    claim_title: bool = False
    exempt: bool = False
    # The marker keeps the overview the title call returns (missing-target placement's recovered rows).
    overview: bool = False


def idle_policy(uid, conversation, trigger, first_open_at):
    if not isinstance(conversation, Conversation) or not conversation.idle_backlog:
        return IdlePolicy()
    from database.conversation_idle_policy import idle_processing_policy
    from config.policy.kill_switches import kill_switch

    automatic = trigger not in {ProcessingTrigger.USER_REPROCESS, ProcessingTrigger.MERGE, ProcessingTrigger.FIRST_OPEN}
    marker, claim = idle_processing_policy(uid, conversation.id, claim_title=automatic)
    if not marker:
        return IdlePolicy()
    mode = marker.get('mode')
    opened_at = marker.get('opened_at')
    first_exempt = (
        mode == 'title_emoji_full_on_open'
        and trigger is ProcessingTrigger.FIRST_OPEN
        and first_open_at is not None
        and opened_at == first_open_at
        and kill_switch('BATCH_IDLE_BACKLOG_OPEN_EXEMPT', log=False)
    )
    if first_exempt:
        from utils.batch_pipeline.idle_metrics import FIRST_OPEN

        FIRST_OPEN.inc()
    from utils.generated_compute import authorize_idle_dispatch

    exempt = first_exempt or (mode == 'full' and trigger in _FULL_IDLE_TRIGGERS)
    authorize_idle_dispatch(uid, conversation.id, full=exempt, title=claim)
    return IdlePolicy(
        mode, automatic and mode != 'full', opened_at is not None, claim, exempt, marker.get('overview') is True
    )


def apply_idle_minimum(uid, conversation, write, policy):
    if policy.claim_title:
        from utils.sync.minimal_redrive import generate_title
        from models.conversation_emoji import fallback_emoji

        try:
            title, overview = generate_title(uid, conversation.get_transcript(False))
            conversation.structured.title = title
            if policy.overview:
                conversation.structured.overview = overview
            conversation.structured.title_provenance = None
            conversation.structured.emoji = fallback_emoji('', conversation.structured.category)
            write['structured'] = conversation.structured.model_dump()
        except Exception as error:
            logging.getLogger(__name__).warning('event=idle_backlog_title error=%s', type(error).__name__)
    conversation.deferred = policy.mode == 'title_emoji_full_on_open'
    write.update(deferred=conversation.deferred, summary_blocked_reason='idle_backlog', _idle_automatic=True)
