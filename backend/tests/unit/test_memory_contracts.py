from pydantic import ValidationError

from models.memory_contracts import (
    DurableMemoryPatch,
    L1MemoryArchiveClass,
    L1MemoryArchiveItem,
    LifecycleState,
    deterministic_contract_id,
)


def test_durable_memory_patch_requires_target_for_merge_update_and_add_evidence():
    for decision in ["merge", "update", "add_evidence", "skip_duplicate"]:
        try:
            DurableMemoryPatch(
                patch_id="patch_1",
                packet_id="pkt_1",
                run_id="memory_test",
                observed_head_commit_id="head_1",
                idempotency_key="idem_1",
                decision=decision,
                result_status=LifecycleState.active,
                evidence_ids=["ev_1"],
            )
        except ValidationError as exc:
            assert "target_memory_id" in str(exc)
        else:
            raise AssertionError(f"{decision} should require target_memory_id")


def test_durable_memory_patch_idempotency_key_is_deterministic():
    first = deterministic_contract_id(
        "durable-patch",
        {"packet_id": "pkt_1", "decision": "add", "memory_text": "User prefers automatic memory capture."},
    )
    second = deterministic_contract_id(
        "durable-patch",
        {"memory_text": "User prefers automatic memory capture.", "decision": "add", "packet_id": "pkt_1"},
    )

    assert first == second
    assert len(first) == 64


def test_l1_archive_item_uses_only_general_or_sensitive_and_deterministic_id():
    item = L1MemoryArchiveItem(
        user_id="user_1",
        source_id="raw_voice_1",
        source_type="voice_transcript",
        text="User was troubleshooting Rust graphics fog and TAA settings.",
        evidence_quotes=["why does the distance look foggy in Rust with TAA"],
        source_refs=[{"unit_id": "seg_1", "quote": "why does the distance look foggy in Rust with TAA"}],
        speaker_label="speaker_0",
        confidence="medium",
    )

    assert item.schema_version == "l1_memory_archive_item.v1"
    assert item.archive_class == L1MemoryArchiveClass.general
    assert item.archive_id.startswith("l1_")
    assert item.normal_search_allowed is True
    assert item.is_stable_profile_fact is False

    same = L1MemoryArchiveItem(
        user_id="user_1",
        source_id="raw_voice_1",
        source_type="voice_transcript",
        text="User was troubleshooting Rust graphics fog and TAA settings.",
        evidence_quotes=["why does the distance look foggy in Rust with TAA"],
        source_refs=[{"unit_id": "seg_1", "quote": "why does the distance look foggy in Rust with TAA"}],
        speaker_label="speaker_0",
        confidence="medium",
    )
    assert same.archive_id == item.archive_id


def test_l1_archive_item_normalizes_secrets_to_sensitive_and_blocks_normal_search():
    item = L1MemoryArchiveItem(
        user_id="user_1",
        source_id="desktop_1",
        source_type="screenshot_ocr",
        text="A password is visible in the terminal.",
        archive_class="general",
        evidence_quotes=["password: hunter2"],
        risk_flags=["credential"],
    )

    assert item.archive_class == L1MemoryArchiveClass.sensitive
    assert item.normal_search_allowed is False
    assert item.allowed_use == "restricted_archive_only"


def test_l1_archive_rejects_route_like_classes():
    try:
        L1MemoryArchiveItem(
            user_id="user_1",
            source_id="raw_chat_1",
            source_type="chat_exchange",
            text="User said something useful.",
            archive_class="working_note",
            evidence_quotes=["useful"],
        )
    except ValidationError as exc:
        assert "archive_class" in str(exc)
    else:
        raise AssertionError("L1 archive must not accept working_note/review/context_only classes")
