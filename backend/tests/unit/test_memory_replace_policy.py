"""Universal memory source-replacement and cascade-delete invariants."""

from __future__ import annotations

import ast
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROCESS_CONVERSATION_PATH = BACKEND_DIR / "utils" / "conversations" / "process_conversation.py"
CONVERSATIONS_ROUTER_PATH = BACKEND_DIR / "routers" / "conversations.py"

from tests.support.memory_process_conversation import pc  # noqa: F401 - pytest fixture
from utils.conversations.owner_attribution import OwnerAttributionEvidence


def _function_body(source: str, fn_name: str) -> str:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == fn_name:
            start = node.lineno - 1
            end = node.end_lineno
            lines = source.splitlines()
            return "\n".join(lines[start:end])
    raise AssertionError(f"{fn_name} not found")


def test_conversation_extraction_has_no_historical_writer_or_selector():
    """Conversation finalization has one canonical source-replacement path."""
    source = PROCESS_CONVERSATION_PATH.read_text(encoding="utf-8")
    body = _function_body(source, "_extract_memories_inner")
    assert "_extract_memories_canonical" in body
    assert "memory_system" not in body
    assert "delete_memories_for_conversation" not in source
    assert "memories_db.save_memories" not in source


def test_canonical_extract_replaces_only_after_successful_parse():
    """Canonical re-extract must submit one replacement after extraction completes."""
    source = PROCESS_CONVERSATION_PATH.read_text(encoding="utf-8")
    body = _function_body(source, "_extract_memories_canonical")
    extract_idx = body.index("extract_canonical_l1_memory_candidates")
    replace_idx = body.index("replace_conversation_memories")
    assert extract_idx < replace_idx
    assert "retract_conversation_memories" not in body
    assert "memory_service.write" not in body


def test_cascade_delete_cleans_memories_before_conversation_doc():
    """Cascade delete must remove memories/action-items before the conversation document."""
    source = CONVERSATIONS_ROUTER_PATH.read_text(encoding="utf-8")
    fn_start = source.index("def delete_conversation(")
    fn_end = source.index("\n@router.", fn_start)
    body = source[fn_start:fn_end]
    conv_delete_idx = body.index("delete_conversation_and_frame_evidence")
    cascade_idx = body.index("if cascade:")
    memories_idx = body.index("memory_service.retract_conversation_memories")
    action_items_idx = body.index("delete_action_items_for_conversation")
    assert cascade_idx < memories_idx < conv_delete_idx
    assert cascade_idx < action_items_idx < conv_delete_idx


def test_universal_reextract_failure_preserves_existing_memories(monkeypatch, pc):
    """Strict extraction failure must not submit a source replacement."""
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured

    # Intercept the MemoryService created inside _extract_memories_canonical
    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)

    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(side_effect=Exception("llm down")),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-canonical-preserve",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[],
    )

    with pytest.raises(Exception, match="llm down"):
        pc._extract_memories_inner("uid-canonical-preserve", conversation)

    mock_service.replace_conversation_memories.assert_not_called()


def test_universal_reextract_valid_empty_replaces_existing_source_state(monkeypatch, pc):
    """A valid empty extraction is an authoritative source replacement."""
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(pc, "extract_canonical_l1_memory_candidates", MagicMock(return_value=[]))
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-canonical-empty",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[],
    )

    result = pc._extract_memories_inner("uid-canonical-empty", conversation)

    assert result.count == 0
    mock_service.replace_conversation_memories.assert_called_once_with(
        "uid-canonical-empty",
        conversation.id,
        [],
    )


def test_canonical_capture_preserves_prior_state_when_candidate_has_any_ungrounded_quote(monkeypatch, pc):
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="The user was diagnosed with condition X.",
                    evidence_quotes=[
                        "We discussed ordinary weekend plans",
                        "I was diagnosed with condition X",
                    ],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                )
            ]
        ),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-fabricated-quote",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="We discussed ordinary weekend plans and a grocery list.",
                speaker="SPEAKER_00",
                is_user=True,
                start=0.0,
                end=4.0,
            )
        ],
    )

    result = pc._extract_memories_canonical("uid-quote-grounding", conversation, db_client=MagicMock())

    # No replacement is submitted, so the source keeps the memories it already
    # has — and finalization still returns, so the caller's action items, audio
    # files and created webhook are not collateral of an extraction verdict.
    assert result.count == 0
    mock_service.replace_conversation_memories.assert_not_called()


@pytest.mark.parametrize("markers_unavailable", [False, True])
def test_canonical_capture_persists_candidate_predicate_and_arguments(monkeypatch, pc, markers_unavailable):
    """Object qualifiers and decision states carried by the extraction
    candidate must reach the persisted Memory, not be silently dropped."""
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="I am moving to Boston.",
                    evidence_quotes=["I am moving to Boston."],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                    predicate="moving_to",
                    arguments={"decision": "proposed", "object": "Boston"},
                )
            ]
        ),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-predicate-persist",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I am moving to Boston.",
                speaker="SPEAKER_00",
                is_user=True,
                start=0.0,
                end=4.0,
            )
        ],
    )

    # Ordinary/free extraction must hand committed rows to the decision owner;
    # Dream allowlist and paid cleanup rollout are independent.
    from utils.memory import canonical_consolidation as observation_intake

    intake = MagicMock()
    monkeypatch.setenv('DREAM_AGENT_ELIGIBILITY', 'allowlist')
    monkeypatch.setenv('DREAM_AGENT_UID_ALLOWLIST', '')
    monkeypatch.setattr(observation_intake, 'complete_observation_intake', intake)
    from database.conversation_markers import ConversationMarkersUnavailable

    feedback = MagicMock(return_value=("Synthetic rejection",))
    if markers_unavailable:
        feedback.side_effect = ConversationMarkersUnavailable("lookup interrupted")
    monkeypatch.setattr(pc, "get_recent_rejected_memory_examples", feedback)
    result = pc._extract_memories_canonical("uid-predicate-persist", conversation, db_client=MagicMock())
    feedback.assert_called_once()
    expected = () if markers_unavailable else ("Synthetic rejection",)
    assert pc.extract_canonical_l1_memory_candidates.call_args.kwargs["rejected_memory_examples"] == expected
    intake.assert_called_once()
    assert intake.call_args.kwargs['memory_ids'] == [
        mock_service.replace_conversation_memories.call_args.args[2][0]['id']
    ]

    assert result.count == 1
    written = mock_service.replace_conversation_memories.call_args.args[2]
    assert len(written) == 1
    assert written[0]["predicate"] == "moving_to"
    assert written[0]["arguments"] == {"decision": "proposed", "object": "Boston"}


def test_canonical_capture_preserves_prior_state_when_the_extractor_never_returns_a_batch(monkeypatch, pc):
    """A provider failure is not a verdict on the source's existing memories.

    ``strict=True`` makes the extractor raise instead of returning an empty
    batch that would retract them. Skipping the replacement is that whole
    protection; propagating the raise additionally aborts the caller's
    finalization.
    """
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment
    from models.memory_contracts import WorkingObservationExtractionError

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(side_effect=WorkingObservationExtractionError("invoke")),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-extractor-unavailable",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="We discussed ordinary weekend plans and a grocery list.",
                speaker="SPEAKER_00",
                is_user=True,
                start=0.0,
                end=4.0,
            )
        ],
    )

    result = pc._extract_memories_canonical("uid-extractor-unavailable", conversation, db_client=MagicMock())

    assert result.count == 0
    mock_service.replace_conversation_memories.assert_not_called()


def test_canonical_capture_survives_an_external_text_extractor_failure(monkeypatch, pc):
    """External-integration intake has the same extractor-failure boundary."""
    # This asserts the eager extraction seam; the dedupe-on external path
    # (prompt-memories resolution + l1 fingerprint) is covered separately.
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'false')
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.memory_contracts import MemoryExtractionError

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_memories_from_text",
        MagicMock(side_effect=MemoryExtractionError("external_text_memory_extractor")),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-external-extractor-unavailable",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.external_integration,
        external_data={"text": "A long enough external note to reach the extractor.", "text_source": "other"},
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[],
    )

    result = pc._extract_memories_canonical("uid-external-extractor", conversation, db_client=MagicMock())

    assert result.count == 0
    mock_service.replace_conversation_memories.assert_not_called()


def test_canonical_capture_drops_only_the_ungrounded_candidate(monkeypatch, pc):
    """One ungrounded candidate must not discard its grounded siblings."""
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="The user works at Acme.",
                    evidence_quotes=["I work at Acme"],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                ),
                SimpleNamespace(
                    content="The user was diagnosed with condition X.",
                    evidence_quotes=["I was diagnosed with condition X"],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                ),
            ]
        ),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-partially-grounded",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I work at Acme and we talked about the grocery list.",
                speaker="SPEAKER_00",
                is_user=True,
                start=0.0,
                end=4.0,
            )
        ],
    )

    result = pc._extract_memories_canonical("uid-partial-grounding", conversation, db_client=MagicMock())

    assert result.count == 1
    replacement_payloads = mock_service.replace_conversation_memories.call_args.args[2]
    assert len(replacement_payloads) == 1
    assert replacement_payloads[0]["content"] == "The user works at Acme."


def test_canonical_capture_accepts_an_extractor_that_yields_no_candidates(monkeypatch, pc):
    """An extractor that returns zero candidates is a quiet conversation, not a failed run.

    The all-ungrounded guard must key off candidates the loop actually saw. Keying
    off the returned container's truthiness misreads any truthy-but-empty iterable
    (a generator's stand-in, a test double) as "every candidate failed grounding"
    and aborts conversation finalization for a conversation with nothing to learn.
    """
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    # Truthy, but yields nothing — exactly what a bare MagicMock extractor does.
    monkeypatch.setattr(pc, "extract_canonical_l1_memory_candidates", MagicMock(return_value=MagicMock()))
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-no-candidates",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="We talked about the weather.",
                speaker="SPEAKER_00",
                is_user=True,
                start=0.0,
                end=4.0,
            )
        ],
    )

    result = pc._extract_memories_canonical("uid-no-candidates", conversation, db_client=MagicMock())

    assert result.count == 0
    replacement_payloads = mock_service.replace_conversation_memories.call_args.args[2]
    assert replacement_payloads == []


@pytest.mark.parametrize(
    "matched_segments",
    [
        [
            SimpleNamespace(is_user=True, person_id=None, speaker="SPEAKER_00", speaker_id=0),
            SimpleNamespace(is_user=False, person_id="sarah", speaker="SPEAKER_01", speaker_id=1),
        ],
        [
            SimpleNamespace(is_user=False, person_id="sarah", speaker="SPEAKER_01", speaker_id=1),
            SimpleNamespace(is_user=False, person_id=None, speaker="SPEAKER_01", speaker_id=1),
        ],
    ],
    ids=["user-and-identified", "identified-and-unidentified"],
)
def test_canonical_capture_requires_every_grounded_segment_to_resolve_to_one_subject(matched_segments, pc):

    subject_id, attribution, subject_kind = pc._l1_subject_from_matched_segments(
        source_id="conv-mixed-subject",
        matched_segments=matched_segments,
        owner_evidence=OwnerAttributionEvidence.from_segments(matched_segments),
    )

    assert subject_id is None
    assert attribution == pc.SubjectAttribution.unknown
    assert subject_kind == "unknown"


@pytest.mark.parametrize("legacy", [False, True])
def test_canonical_capture_known_non_user_speaker_overrides_model_about_user(monkeypatch, pc, legacy):
    monkeypatch.delenv('CONVERSATIONS_V3_MEMORY_HYGIENE', raising=False)
    if legacy:
        monkeypatch.setenv('CONVERSATIONS_V3_MEMORY_HYGIENE', 'off')
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="The speaker works at Acme.",
                    evidence_quotes=["I work at Acme!"],
                    speaker_label="SPEAKER_01",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                )
            ]
        ),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-third-party-subject",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I work at Acme.",
                speaker="SPEAKER_01",
                is_user=False,
                person_id="other-person",
                start=0.0,
                end=4.0,
            )
        ],
    )

    result = pc._extract_memories_canonical("uid-subject", conversation, db_client=MagicMock())

    if not legacy:
        assert result.count == 0
        assert mock_service.replace_conversation_memories.call_args.args[2] == []
        return
    assert result.count == 1
    replacement_payloads = mock_service.replace_conversation_memories.call_args.args[2]
    assert len(replacement_payloads) == 1
    payload = replacement_payloads[0]
    assert payload["subject_entity_id"] == "person:other-person"
    assert payload["subject_attribution"] == "third_party"


def test_canonical_capture_logs_text_free_regime_and_attribution_decision(monkeypatch, caplog, pc):
    monkeypatch.setenv('CONVERSATIONS_V3_MEMORY_HYGIENE', 'off')  # Inspect the legacy persisted attribution.
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    memory_text = "The other speaker works at a confidential company."
    quote_text = "I work at a confidential company"
    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content=memory_text,
                    evidence_quotes=[quote_text],
                    speaker_label="SPEAKER_01",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                )
            ]
        ),
    )
    conversation = Conversation(
        id="conv-desktop-decision-log",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.desktop,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I own this account",
                speaker="SPEAKER_00",
                is_user=True,
                start=0.0,
                end=2.0,
            ),
            TranscriptSegment(
                text=f"{quote_text}.",
                speaker="SPEAKER_01",
                is_user=False,
                person_id="other-person",
                start=2.0,
                end=4.0,
            ),
        ],
    )

    with caplog.at_level(logging.INFO, logger=pc.__name__):
        result = pc._extract_memories_canonical(
            "uid-decision-log",
            conversation,
            db_client=MagicMock(),
        )

    assert result.count == 1
    messages = [
        record.getMessage() for record in caplog.records if "canonical_memory_decision_path.v1" in record.getMessage()
    ]
    assert len(messages) == 1
    event = json.loads(messages[0].split("canonical_memory_decision_path.v1 ", 1)[1])
    assert event == {
        "attribution_disagreed": True,
        "capture_regime": "desktop",
        "conversation_id": conversation.id,
        "distinct_speaker_ids": 2,
        "memory_id": mock_service.replace_conversation_memories.call_args.args[2][0]["id"],
        "model_about": "primary_user",
        # One speaker was flagged as the owner here. 0 (owner never identified) and
        # >1 (impossible -- an account has one owner) are the states that decide
        # whether anything from this conversation can ever be promoted, and neither
        # is derivable from distinct_speaker_ids.
        "owner_speaker_ids": 1,
        "owner_trust": "unique_owner",
        "stage": "capture",
        "subject_attribution": "third_party",
        "uid": "uid-decision-log",
    }
    assert memory_text not in messages[0]
    assert quote_text not in messages[0]
    payload = mock_service.replace_conversation_memories.call_args.args[2][0]
    assert payload["evidence"][0]["attribution"] == "third_party"


def test_canonical_capture_rejection_feedback_fetch_is_bounded_to_the_orchestration_boundary(monkeypatch, pc):
    fallback = MagicMock()
    monkeypatch.setattr(pc, "record_fallback", fallback)
    monkeypatch.setattr(
        pc,
        "get_recent_rejected_memory_examples",
        lambda uid, *, db_client, impact: (f"rejected-for-{uid}",),
    )

    assert pc._rejected_memory_examples_for_l1("uid-feedback", db_client=object()) == ("rejected-for-uid-feedback",)
    fallback.assert_not_called()

    monkeypatch.setattr(
        pc,
        "get_recent_rejected_memory_examples",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("query unavailable")),
    )

    assert pc._rejected_memory_examples_for_l1("uid-feedback", db_client=object()) == ()
    fallback.assert_called_once_with(
        component="other",
        from_mode="canonical_l1_rejection_feedback",
        to_mode="extraction_without_rejection_feedback",
        reason="other",
        outcome="degraded",
    )


def test_canonical_capture_maps_rendered_contact_name_back_to_person_id(monkeypatch, pc):
    monkeypatch.setenv('CONVERSATIONS_V3_MEMORY_HYGIENE', 'off')  # Inspect the legacy persisted attribution.
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="Sarah prefers early flights.",
                    evidence_quotes=["I prefer early flights"],
                    speaker_label="Sarah",
                    speaker_scope="session-local",
                    about="Sarah",
                    risk_flags=[],
                    archive_class="general",
                )
            ]
        ),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-contact-name",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I prefer early flights.",
                speaker="SPEAKER_01",
                is_user=False,
                person_id="contact-sarah",
                start=0.0,
                end=4.0,
            )
        ],
    )

    result = pc._extract_memories_canonical(
        "uid-contact-name",
        conversation,
        db_client=MagicMock(),
    )

    assert result.count == 1
    payload = mock_service.replace_conversation_memories.call_args.args[2][0]
    assert payload["subject_entity_id"] == "person:contact-sarah"
    assert payload["subject_attribution"] == "third_party"
    assert payload["subject_kind"] == "person"
    assert payload["evidence"][0]["quote_refs"][0]["speaker_label"] == "SPEAKER_01"


def test_canonical_voice_payload_preserves_owner_lineage_and_capture_provenance(monkeypatch, pc):
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="The user prefers early flights.",
                    evidence_quotes=["I prefer early flights."],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                )
            ]
        ),
    )
    captured_at = datetime(2026, 6, 1, 9, 30, tzinfo=timezone.utc)
    conversation = Conversation(
        id="conv-owner-lineage",
        created_at=datetime(2026, 6, 1, 10, tzinfo=timezone.utc),
        started_at=captured_at,
        finished_at=datetime(2026, 6, 1, 10, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I prefer early flights.",
                speaker="SPEAKER_00",
                speaker_id=0,
                speaker_id_scope="conv-owner-lineage:0",
                is_user=True,
                speaker_match_source="conversation_voice",
                start=0.0,
                end=4.0,
            ),
            TranscriptSegment(
                text="The meeting starts at noon.",
                speaker="SPEAKER_01",
                speaker_id=1,
                speaker_id_scope="conv-owner-lineage:1",
                is_user=False,
                start=4.0,
                end=8.0,
            ),
        ],
    )

    result = pc._extract_memories_canonical("uid-owner-lineage", conversation, db_client=MagicMock())

    assert result.count == 1
    evidence = mock_service.replace_conversation_memories.call_args.args[2][0]["evidence"][0]
    assert evidence["source_id"] == "conv-owner-lineage"
    assert evidence["source_type"] == "conversation"
    assert evidence["source_signal"] == "transcription"
    assert evidence["attribution"] == "user_spoken"
    assert evidence["lineage_id"] == "conv-owner-lineage"
    assert evidence["independence_group"] == "conv-owner-lineage"
    assert evidence["captured_at"] == captured_at.isoformat().replace("+00:00", "Z")


def test_owner_source_attribution_never_uses_subject_fallback_without_owner_quote(pc):
    from models.transcript_segment import TranscriptSegment

    segments = [
        TranscriptSegment(
            text="I own this account.",
            speaker="SPEAKER_00",
            speaker_id=0,
            speaker_id_scope="conv-owner-fallback:0",
            is_user=True,
            speaker_match_source="conversation_voice",
            start=0.0,
            end=1.0,
        ),
        TranscriptSegment(
            text="I prefer a different schedule.",
            speaker="SPEAKER_01",
            speaker_id=1,
            speaker_id_scope="conv-owner-fallback:1",
            is_user=False,
            start=1.0,
            end=2.0,
        ),
    ]

    assert not pc._l1_owner_spoken_for_grounded_quotes([], segments)
    assert not pc._l1_owner_spoken_for_grounded_quotes(["I prefer a different schedule."], segments)
    assert pc._l1_owner_spoken_for_grounded_quotes(["I own this account."], segments)


def test_canonical_capture_quote_speaker_overrides_hallucinated_user_label(monkeypatch, pc):
    monkeypatch.setenv('CONVERSATIONS_V3_MEMORY_HYGIENE', 'off')  # Inspect the legacy persisted attribution.
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="The speaker works at Acme.",
                    evidence_quotes=["I work at Acme!"],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                )
            ]
        ),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-spoofed-speaker",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I work at Acme.",
                speaker="SPEAKER_01",
                is_user=False,
                person_id="other-person",
                start=0.0,
                end=4.0,
            )
        ],
    )

    result = pc._extract_memories_canonical("uid-spoofed-speaker", conversation, db_client=MagicMock())

    assert result.count == 1
    replacement_payloads = mock_service.replace_conversation_memories.call_args.args[2]
    assert len(replacement_payloads) == 1
    payload = replacement_payloads[0]
    assert payload["subject_entity_id"] == "person:other-person"
    assert payload["subject_attribution"] == "third_party"


@pytest.mark.parametrize("about", ["the user", "speaker_1"])
def test_canonical_capture_source_scopes_unidentified_subject_from_matched_speaker(monkeypatch, about, pc):
    monkeypatch.setenv('CONVERSATIONS_V3_MEMORY_HYGIENE', 'off')  # Inspect the legacy persisted attribution.
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="The unidentified speaker works at Acme.",
                    evidence_quotes=["I work at Acme!"],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about=about,
                    risk_flags=[],
                    archive_class="general",
                )
            ]
        ),
    )
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    conversation = Conversation(
        id="conv-source-speaker-subject",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I work at Acme.",
                speaker="SPEAKER_01",
                is_user=False,
                start=0.0,
                end=4.0,
            )
        ],
    )

    result = pc._extract_memories_canonical(
        "uid-source-speaker-subject",
        conversation,
        db_client=MagicMock(),
    )

    assert result.count == 1
    payload = mock_service.replace_conversation_memories.call_args.args[2][0]
    expected_subject = pc._source_scoped_l1_subject_id(
        source_id=conversation.id,
        kind="speaker",
        label="SPEAKER_01",
    )
    model_authored_subject = pc._source_scoped_l1_subject_id(
        source_id=conversation.id,
        kind="speaker",
        label="SPEAKER_00",
    )
    if about == "the user":
        # Measured no-owner transcripts cannot ground the model's owner claim.
        assert payload["subject_entity_id"] is None
        assert payload["subject_attribution"] == "unknown"
        assert payload["subject_kind"] == "unknown"
    else:
        assert payload["subject_entity_id"] == expected_subject
        assert payload["subject_entity_id"] != model_authored_subject
        assert payload["subject_kind"] == "speaker"
    assert payload["evidence"][0]["quote_refs"][0]["speaker_label"] == "SPEAKER_01"


def test_canonical_dense_capture_is_bounded_before_atomic_replacement(monkeypatch, pc):
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment
    from utils.llm.working_observations import MAX_WORKING_OBSERVATION_ITEMS

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")

    candidates = [
        SimpleNamespace(
            content=f"Durable observation {index}",
            evidence_quotes=[f"source quote number {index}"],
            speaker_label="SPEAKER_00",
            speaker_scope="session-local",
            about="the user",
            risk_flags=[],
            archive_class="general",
        )
        for index in range(60)
    ]
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(return_value=candidates),
    )
    conversation = Conversation(
        id="conv-dense-capture",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                id=f"segment-{index}",
                text=f"source quote number {index}",
                speaker="SPEAKER_00",
                is_user=True,
                start=float(index),
                end=float(index + 1),
            )
            for index in range(60)
        ],
        is_locked=True,
    )

    result = pc._extract_memories_canonical(
        "uid-dense-capture",
        conversation,
        db_client=MagicMock(),
    )

    payloads = mock_service.replace_conversation_memories.call_args.args[2]
    assert result.count == MAX_WORKING_OBSERVATION_ITEMS
    assert len(payloads) == MAX_WORKING_OBSERVATION_ITEMS
    assert [payload["content"] for payload in payloads] == [
        f"Durable observation {index}" for index in range(MAX_WORKING_OBSERVATION_ITEMS)
    ]


def test_canonical_capture_deduplicates_unknown_subjects_without_using_quote_authors(monkeypatch, pc):
    monkeypatch.setenv('CONVERSATIONS_V3_MEMORY_HYGIENE', 'off')  # Inspect the legacy persisted attribution.
    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum, ConversationSource
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    mock_service = MagicMock()
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content="Prefers tea",
                    evidence_quotes=["I really prefer tea"],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the speaker",
                    risk_flags=[],
                    archive_class="general",
                ),
                SimpleNamespace(
                    content="  PREFERS   TEA ",
                    evidence_quotes=["I really prefer tea"],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the speaker",
                    risk_flags=[],
                    archive_class="general",
                ),
                SimpleNamespace(
                    content="Prefers tea",
                    evidence_quotes=["Tea is my preference"],
                    speaker_label="SPEAKER_01",
                    speaker_scope="session-local",
                    about="the speaker",
                    risk_flags=[],
                    archive_class="general",
                ),
            ]
        ),
    )
    conversation = Conversation(
        id="conv-subject-aware-dedup",
        created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                id="segment-alice",
                text="I really prefer tea.",
                speaker="SPEAKER_00",
                is_user=False,
                person_id="alice",
                start=0.0,
                end=1.0,
            ),
            TranscriptSegment(
                id="segment-bob",
                text="Tea is my preference.",
                speaker="SPEAKER_01",
                is_user=False,
                person_id="bob",
                start=1.0,
                end=2.0,
            ),
        ],
        is_locked=True,
    )

    result = pc._extract_memories_canonical(
        "uid-subject-aware-dedup",
        conversation,
        db_client=MagicMock(),
    )

    payloads = mock_service.replace_conversation_memories.call_args.args[2]
    assert result.count == 1
    assert len(payloads) == 1
    assert payloads[0]["subject_entity_id"] is None
    assert payloads[0]["subject_attribution"] == "unknown"
    assert payloads[0]["subject_kind"] == "unknown"


@pytest.mark.parametrize("race", ["revision", "tombstone", "account", "authority", "none"])
def test_replacement_historical_override_refuses_lost_source(monkeypatch, race):
    from database.conversation_effect_fence import ConversationEffectFenced, ConversationEffectSource
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.memory import memory_service

    source_path = ("users", "fixture-user", "conversations", "fixture-conversation")
    override_path = ("users", "fixture-user", "memory_historical_overrides", "fixture-memory")
    client = StrictFirestore({source_path: {"sync_content_revision": 2}})
    service = memory_service.MemoryService(db_client=client)
    monkeypatch.setattr(service, "ensure_canonical_mutation_ready", lambda uid: None)

    def replace_then_race(*args, **kwargs):
        assert kwargs["effect_source"] == ConversationEffectSource("fixture-conversation", 2, None)
        if race == "revision":
            client.rows[source_path]["sync_content_revision"] += 1
        elif race == "tombstone":
            client.rows[("users", "fixture-user", "deleted_conversations", "fixture-conversation")] = {}
        elif race == "account":
            client.rows[("account_deletions", "fixture-user")] = {"wipe_status": "running"}
        elif race == "authority":
            client.rows[source_path].update(finalization_engine="go", finalization_owner_epoch=1)
        return {"retracted_memory_ids": ["fixture-memory"]}

    monkeypatch.setattr(memory_service, "replace_conversation_sourced_memories", replace_then_race)

    def replace():
        service.replace_conversation_memories(
            "fixture-user",
            "fixture-conversation",
            [],
            effect_source=ConversationEffectSource("fixture-conversation", 2, None),
        )

    if race == "none":
        replace()
        assert client.rows[override_path]["status"] == "tombstoned"
    else:
        with pytest.raises(ConversationEffectFenced):
            replace()
        assert override_path not in client.rows
        assert not client.transactions[-1].has_written


def test_a_skipped_memory_is_not_reported_as_saved(monkeypatch, pc):
    from datetime import timedelta

    from models.conversation import Conversation
    from models.conversation_enums import CategoryEnum
    from models.structured import Structured
    from models.transcript_segment import TranscriptSegment

    monkeypatch.setenv('CONVERSATIONS_V3_MEMORY_HYGIENE', 'off')
    mock_service = MagicMock()
    mock_service.replace_conversation_memories.side_effect = lambda _uid, _cid, items, **_: {
        'skipped_memory_ids': [items[0]['id']]
    }
    monkeypatch.setattr(pc, "MemoryService", lambda db_client: mock_service)
    monkeypatch.setattr(pc.users_db, "get_user_language_preference", lambda uid: "en")
    monkeypatch.setattr(
        pc,
        "extract_canonical_l1_memory_candidates",
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content=text,
                    evidence_quotes=[text],
                    speaker_label="SPEAKER_00",
                    speaker_scope="session-local",
                    about="the user",
                    risk_flags=[],
                    archive_class="general",
                )
                for text in ("I live in Oslo", "I enjoy running")
            ]
        ),
    )
    started = datetime(2026, 6, 1, tzinfo=timezone.utc)
    conversation = Conversation(
        id="conv-skipped",
        created_at=started,
        started_at=started,
        finished_at=started + timedelta(hours=1),
        structured=Structured(title="Test", overview="Overview", category=CategoryEnum.personal),
        transcript_segments=[
            TranscriptSegment(
                text="I live in Oslo. I enjoy running.", speaker="SPEAKER_00", is_user=True, start=0.0, end=4.0
            )
        ],
    )

    result = pc._extract_memories_canonical("uid-skipped", conversation, db_client=MagicMock())

    assert len(mock_service.replace_conversation_memories.call_args.args[2]) == 2
    assert result.count == 1
