"""Bounded repair orchestration for generated conversation-note presentation."""

import logging
from typing import Iterable, Optional, Sequence


from models.structured import Structured  # type: ignore[reportAttributeAccessIssue]  # SDK/fallback export is runtime-complete.
from utils.llm.meeting_notes_validation import (
    PRESENTATION_CONTRACT_VERSION,
    enforce_structured_presentation_contract,
    lead_title_with_people,
    presentable_title_people,
)

logger = logging.getLogger(__name__)


def _record_contract(*, outcome: str, reasons: Iterable[str]) -> None:
    try:
        from utils.metrics import OMI_CONVERSATION_NOTE_PRESENTATION_TOTAL
    except ImportError:  # pragma: no cover - isolated import harness only
        return
    for reason in reasons:
        OMI_CONVERSATION_NOTE_PRESENTATION_TOTAL.labels(
            outcome=outcome, reason=reason, contract_version=PRESENTATION_CONTRACT_VERSION
        ).inc()


def enforce_static_conversation_note_presentation(
    structured: Structured,
    transcript_segment_ids: Optional[Iterable[object]],
    *,
    title_people: Sequence[str] = (),
) -> None:
    """Apply presentation repairs within shaped notes' single model-turn budget."""
    report = enforce_structured_presentation_contract(structured, transcript_segment_ids, safe_fallback=True)
    structured.title, led = lead_title_with_people(
        structured.title, presentable_title_people(title_people, transcript_segment_ids)
    )
    if led:
        report.repairs.add('title_people_lead')
    _record_contract(
        outcome='static_repair' if report.repairs else 'passed',
        reasons=sorted(report.repairs | report.violations) or ['ok'],
    )
