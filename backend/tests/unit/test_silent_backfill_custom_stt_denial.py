"""Silent backfill must not report success when the custom-STT gate denies summary work.

scripts/stuck_backfill.py admits a substantive stale in_progress Omi recording with
uses_custom_stt, no prior job and no summary, then requests SILENT_BACKFILL finalization.
When the funded gate is off and the custom-STT processing check denies Omi-paid
post-processing (for example an inactive subscription), main wrote the row completed
with an empty overview and terminal_no_derived_effects, so operators saw a successful
recovery that produced no summary. The regression pins the fix: the recovery refuses
before persistence, keeping the in-progress row untouched for the finalization
workflow's dead-letter path, exactly like the funded-budget denial.
"""

from __future__ import annotations

from datetime import datetime, timezone

from models.conversation import Conversation
from models.conversation_enums import ConversationSource, ConversationStatus
from models.structured import Structured
from models.transcript_segment import TranscriptSegment

from tests.unit.test_process_conversation_free_tier_branch import (
    _capture_all_persists,
    _spy_managed_effects,
    pc,
)


def _omi_custom_stt_recording() -> Conversation:
    """A substantive stale Omi capture: custom STT, in_progress, no summary yet."""
    return Conversation(
        id='stuck-custom-stt',
        created_at=datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
        started_at=datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
        finished_at=datetime(2026, 12, 30, 12, 1, 4, tzinfo=timezone.utc),
        transcript_segments=[
            TranscriptSegment(
                text='Stale recovered capture sentence %d' % i,
                speaker='SPEAKER_00',
                is_user=True,
                start=float(i * 8),
                end=float(i * 8 + 8),
            )
            for i in range(8)
        ],
        source=ConversationSource.omi,
        language='en',
        structured=Structured(),
        status=ConversationStatus.processing,
        uses_custom_stt=True,
    )


def test_silent_backfill_custom_stt_denial_is_not_a_recovery_success(monkeypatch, pc):
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
    spies = _spy_managed_effects(monkeypatch, pc)
    spies['should_defer'].return_value = False
    monkeypatch.setattr(pc, 'should_skip_omi_paid_postprocessing', lambda *a, **kw: True)
    payloads = _capture_all_persists(monkeypatch, pc)
    conversation = _omi_custom_stt_recording()
    refused = False
    try:
        pc.process_conversation('uid', 'en', conversation, trigger=pc.ProcessingTrigger.SILENT_BACKFILL)
    except pc.RecoveryStructureUnavailableError:
        refused = True
    assert payloads == []
    assert refused
    assert conversation.status == ConversationStatus.processing
    spies['get_structured'].assert_not_called()
