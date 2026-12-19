import json
from pathlib import Path

import pytest

from scripts.validate_storage_lifecycle import (
    LEGACY_DELETE_RULES,
    validate_against_live,
    validate_desired_document,
    validate_notifications,
)

DEPLOY_DIR = Path(__file__).resolve().parents[2] / "deploy" / "storage-lifecycle"
APPLY_FILES = ("prod.json", "development.json", "prod-regional.json")
ROLLBACK_FILES = ("prod.rollback.json", "development.rollback.json", "prod-regional.rollback.json")
RETIRED_CHUNKS_DELETE = {
    "action": {"type": "Delete"},
    "condition": {
        "isLive": False,
        "numNewerVersions": 1,
        "matchesPrefix": ["chunks/"],
        "matchesSuffix": [".opus.enc"],
    },
}


def _load(name: str) -> dict:
    return json.loads((DEPLOY_DIR / name).read_text(encoding="utf-8"))


def _rules(document: dict) -> list:
    return document["lifecycle"]["rule"]


def test_checked_in_documents_pass_the_source_contract():
    for name in APPLY_FILES + ROLLBACK_FILES:
        assert validate_desired_document(_load(name)) == [], name


def test_no_delete_rule_can_reach_protected_audio_prefixes():
    protected = ("chunks/", "raw-live/", "record-wal/", "audio-outbox/")
    for name in APPLY_FILES + ROLLBACK_FILES:
        for rule in _rules(_load(name)):
            if rule["action"]["type"] != "Delete":
                continue
            prefixes = rule["condition"].get("matchesPrefix")
            assert prefixes, f"{name}: unscoped Delete rule"
            for prefix in prefixes:
                for guard in protected:
                    assert not prefix.startswith(guard), f"{name}: {prefix} touches {guard}"
                    assert not guard.startswith(prefix), f"{name}: {prefix} touches {guard}"


def test_apply_files_declare_reviewed_coldline_rules():
    for name in APPLY_FILES:
        set_class = [
            r
            for r in _rules(_load(name))
            if r["action"]["type"] == "SetStorageClass" and r["action"]["storageClass"] == "COLDLINE"
        ]
        if name == "prod.json":
            assert len(set_class) == 2, name
            chunks_rule, canonical_rule = set_class
            assert chunks_rule["condition"]["age"] == 30
            assert chunks_rule["condition"]["matchesPrefix"] == ["chunks/"]
            assert chunks_rule["condition"]["sizeAboveBytes"] == 131072
            assert canonical_rule == {
                "action": {"type": "SetStorageClass", "storageClass": "COLDLINE"},
                "condition": {
                    "age": 30,
                    "matchesPrefix": ["raw-live/", "record-wal/", "audio-outbox/"],
                    "matchesStorageClass": ["STANDARD", "MULTI_REGIONAL"],
                    "sizeAboveBytes": 131072,
                },
            }
        else:
            assert len(set_class) == 1, name
            rule = set_class[0]
            assert rule["condition"]["age"] == 30
            assert rule["condition"]["matchesPrefix"] == ["chunks/"]


def test_prod_coldline_rule_is_pinned_to_batch_suffixes():
    set_class = [
        r
        for r in _rules(_load("prod.json"))
        if r["action"]["type"] == "SetStorageClass"
        and r["action"]["storageClass"] == "COLDLINE"
        and r["condition"].get("matchesPrefix") == ["chunks/"]
    ]
    assert len(set_class) == 1
    rule = set_class[0]
    assert rule["condition"]["matchesSuffix"] == [".batch.enc", ".batch.bin"], (
        "prod Coldline transitions must stay scoped to the large batch artifacts; "
        "small .opus.enc chunks never pay back Coldline Class A pricing (p76)"
    )


def test_prod_has_no_archive_rule():
    assert all(rule["action"].get("storageClass") != "ARCHIVE" for rule in _rules(_load("prod.json"))), (
        "David dropped the existing-stock Archive transition on 2026-11-02; " "prod apply must never reinstall it"
    )


@pytest.mark.parametrize("name", tuple(name for name in APPLY_FILES + ROLLBACK_FILES if "regional" not in name))
def test_archive_rule_is_rejected_in_every_private_cloud_variant(name):
    document = _load(name)
    document["lifecycle"]["rule"].append(
        {
            "action": {"type": "SetStorageClass", "storageClass": "ARCHIVE"},
            "condition": {
                "age": 90,
                "matchesPrefix": ["chunks/"],
                "matchesStorageClass": ["COLDLINE"],
                "matchesSuffix": [".batch.enc", ".batch.bin"],
            },
        }
    )
    errors = validate_desired_document(document)
    assert any("must set storageClass COLDLINE" in e and "ARCHIVE" in e for e in errors), errors


def test_prod_re_declares_the_two_legacy_delete_rules_verbatim():
    for name in ("prod.json", "prod.rollback.json"):
        rules = _rules(_load(name))
        assert {"action": {"type": "Delete"}, "condition": {"age": 3, "matchesPrefix": ["merged/"]}} in rules, name
        assert {"action": {"type": "Delete"}, "condition": {"age": 30, "matchesPrefix": ["playback/"]}} in rules, name
        for legacy in LEGACY_DELETE_RULES:
            assert legacy in rules, name


def test_prod_rollback_only_removes_canonical_coldline_rule():
    desired = _load("prod.json")
    before = _load("prod.rollback.json")
    desired_rules, before_rules = _rules(desired), _rules(before)
    assert RETIRED_CHUNKS_DELETE not in desired_rules
    assert RETIRED_CHUNKS_DELETE not in before_rules
    added = [rule for rule in desired_rules if rule not in before_rules]
    removed = [rule for rule in before_rules if rule not in desired_rules]
    assert removed == []
    assert added == [
        {
            "action": {"type": "SetStorageClass", "storageClass": "COLDLINE"},
            "condition": {
                "age": 30,
                "matchesPrefix": ["raw-live/", "record-wal/", "audio-outbox/"],
                "matchesStorageClass": ["STANDARD", "MULTI_REGIONAL"],
                "sizeAboveBytes": 131072,
            },
        }
    ]
    assert [r for r in desired_rules if r["action"]["type"] == "Delete"] == [
        r for r in before_rules if r["action"]["type"] == "Delete"
    ]


def test_prod_live_check_rejects_retention_drift_and_accepts_only_canonical_coldline():
    desired = _load("prod.json")
    before = _load("prod.rollback.json")
    # Ordered rule set from the Dec 19 production describe at metageneration 38.
    live = {
        "name": "omi-private-cloud-sync",
        "metageneration": "38",
        "versioning": {"enabled": True},
        "lifecycle": {
            "rule": [
                {"action": {"type": "Delete"}, "condition": {"age": 30, "matchesPrefix": ["playback/"]}},
                {
                    "action": {"type": "SetStorageClass", "storageClass": "COLDLINE"},
                    "condition": {
                        "age": 30,
                        "matchesPrefix": ["chunks/"],
                        "matchesStorageClass": ["STANDARD", "MULTI_REGIONAL"],
                        "matchesSuffix": [".batch.enc", ".batch.bin"],
                        "sizeAboveBytes": "131072",
                    },
                },
                {
                    "action": {"type": "Delete"},
                    "condition": {
                        "daysSinceNoncurrentTime": 7,
                        "isLive": False,
                        "matchesPrefix": ["playback/", "merged/"],
                    },
                },
                {"action": {"type": "Delete"}, "condition": {"age": 3, "matchesPrefix": ["merged/"]}},
            ]
        },
    }
    assert validate_against_live(before, live, expect_applied=True) == []
    assert validate_against_live(desired, live) == []
    live["lifecycle"] = json.loads(json.dumps(desired["lifecycle"]))
    assert validate_against_live(before, live) == []
    live["lifecycle"]["rule"][1]["condition"]["sizeAboveBytes"] = "131072"
    live["lifecycle"]["rule"][2]["condition"]["sizeAboveBytes"] = "131072"
    expected_after = _load("prod.json")
    assert validate_against_live(expected_after, live, expect_applied=True) == []
    apply_rules = _rules(expected_after)
    assert validate_against_live(before, live, allow_rule_removal_of=apply_rules) == []
    assert any(
        "drops a rule that is live" in error
        for error in validate_against_live(before, live, allow_rule_removal_of=_rules(before))
    )
    later_live = {**live, "lifecycle": {"rule": _rules(live) + [RETIRED_CHUNKS_DELETE]}}
    assert any(
        "drops a rule that is live" in error
        for error in validate_against_live(before, later_live, allow_rule_removal_of=apply_rules)
    )
    unexpected = {**expected_after, "lifecycle": {"rule": _rules(expected_after) + [RETIRED_CHUNKS_DELETE]}}
    assert validate_against_live(unexpected, live)
    live["lifecycle"]["rule"].pop()
    assert validate_against_live(before, live, allow_rule_removal=True)


@pytest.mark.parametrize("prefix", ("raw-live/", "record-wal/", "audio-outbox/", "raw", ""))
def test_delete_rule_on_canonical_coldline_prefixes_is_rejected(prefix):
    desired = _load("prod.json")
    _rules(desired).append({"action": {"type": "Delete"}, "condition": {"age": 365, "matchesPrefix": [prefix]}})
    errors = validate_desired_document(desired)
    assert any("Delete rule" in error for error in errors), errors


def test_prod_canonical_coldline_requires_128kib_floor_and_30d_age():
    desired = _load("prod.json")
    _rules(desired)[2]["condition"].pop("sizeAboveBytes")
    assert validate_desired_document(desired)
    desired = _load("prod.json")
    _rules(desired)[2]["condition"]["sizeAboveBytes"] = 65536
    assert validate_desired_document(desired)
    desired = _load("prod.json")
    _rules(desired)[2]["condition"]["age"] = 14
    assert validate_desired_document(desired)


def test_dev_rollback_only_drops_coldline():
    apply_rules = _rules(_load("development.json"))
    rollback_rules = _rules(_load("development.rollback.json"))
    assert all(rule["action"]["type"] == "Delete" for rule in rollback_rules)
    assert all(rule in apply_rules for rule in rollback_rules)
    dropped = [rule for rule in apply_rules if rule not in rollback_rules]
    assert [rule["action"]["type"] for rule in dropped] == ["SetStorageClass"]


def test_bucket_wide_set_storage_class_rule_is_rejected():
    errors = validate_desired_document(
        {
            "bucket": "omi-dev-private-cloud-sync",
            "project": "based-hardware-dev",
            "lifecycle": {
                "rule": [
                    {
                        "action": {"type": "SetStorageClass", "storageClass": "COLDLINE"},
                        "condition": {"age": 30},
                    }
                ]
            },
        }
    )
    assert any("prefix-scoped to exactly" in error for error in errors)


def test_unscoped_delete_rule_is_rejected():
    errors = validate_desired_document(
        {
            "bucket": "omi-dev-private-cloud-sync",
            "project": "based-hardware-dev",
            "lifecycle": {"rule": [{"action": {"type": "Delete"}, "condition": {"age": 365}}]},
        }
    )
    assert any("unscoped Delete" in error for error in errors)


def test_delete_rule_on_chunks_is_rejected():
    errors = validate_desired_document(
        {
            "bucket": "omi-dev-private-cloud-sync",
            "project": "based-hardware-dev",
            "lifecycle": {
                "rule": [{"action": {"type": "Delete"}, "condition": {"age": 365, "matchesPrefix": ["chunks/"]}}]
            },
        }
    )
    assert any("can match 'chunks/'" in error for error in errors)


def test_noncurrent_version_rule_is_rejected():
    document = _load("development.json")
    document["lifecycle"]["rule"].append(
        {
            "action": {"type": "SetStorageClass", "storageClass": "COLDLINE"},
            "condition": {"isLive": False, "daysSinceNoncurrentTime": 30},
        }
    )
    errors = validate_desired_document(document)
    assert any("noncurrent" in error for error in errors)


@pytest.mark.parametrize("name", tuple(name for name in APPLY_FILES + ROLLBACK_FILES if "regional" not in name))
def test_retired_scoped_noncurrent_chunk_delete_is_rejected(name):
    desired = _load(name)
    _rules(desired).append(RETIRED_CHUNKS_DELETE)
    assert any("can match 'chunks/'" in error for error in validate_desired_document(desired))


def test_live_rule_not_present_in_desired_fails_without_allow_rule_removal():
    desired = _load("development.json")
    live = {
        "name": "omi-dev-private-cloud-sync",
        "versioning": {"enabled": True},
        "lifecycle": {
            "rule": _rules(desired)[:1]
            + [{"action": {"type": "Delete"}, "condition": {"age": 7, "matchesPrefix": ["scratch/"]}}]
        },
    }
    errors = validate_against_live(desired, live)
    assert any("drops a rule that is live" in error for error in errors)
    assert validate_against_live(desired, live, allow_rule_removal=True) == []


def test_expect_applied_requires_equality_and_versioning_stays_on():
    desired = _load("prod.json")
    live = {"name": "omi-private-cloud-sync", "versioning": {"enabled": True}, "lifecycle": {"rule": _rules(desired)}}
    assert validate_against_live(desired, live, expect_applied=True) == []
    live["versioning"] = {"enabled": False}
    assert any("versioning must be enabled" in error for error in validate_against_live(desired, live))


def test_notification_configs_block_the_apply():
    assert validate_notifications([]) == []
    assert validate_notifications([{"id": "1", "topic": "projects/x/topics/y"}])


def test_non_string_action_type_is_rejected_not_crashed():
    document = _load("development.json")
    document["lifecycle"]["rule"].append(
        {"action": {"type": ["Delete", "SetStorageClass"]}, "condition": {"age": 30, "matchesPrefix": ["chunks/"]}}
    )
    errors = validate_desired_document(document)
    assert any("unsupported action" in error for error in errors)


def test_missing_or_malformed_matches_storage_class_is_rejected():
    document = _load("development.json")
    document["lifecycle"]["rule"] = [
        {
            "action": {"type": "SetStorageClass", "storageClass": "COLDLINE"},
            "condition": {"age": 30, "matchesPrefix": ["chunks/"]},
        }
    ]
    errors = validate_desired_document(document)
    assert any("matchesStorageClass must be exactly" in error for error in errors), "omitted matchesStorageClass"

    document["lifecycle"]["rule"][0]["condition"]["matchesStorageClass"] = ["STANDARD"]
    errors = validate_desired_document(document)
    assert any("matchesStorageClass must be exactly" in error for error in errors), "subset is no longer accepted"

    document["lifecycle"]["rule"][0]["condition"]["matchesStorageClass"] = ["STANDARD", 7]
    errors = validate_desired_document(document)
    assert any("matchesStorageClass must be exactly" in error for error in errors), "malformed element"


def test_scoped_rule_removal_blocks_rules_the_apply_never_declared():
    desired = _load("development.rollback.json")
    apply_rules = _rules(_load("development.json"))
    later_rule = {"action": {"type": "Delete"}, "condition": {"age": 7, "matchesPrefix": ["scratch/"]}}
    live = {
        "name": "omi-dev-private-cloud-sync",
        "versioning": {"enabled": True},
        "lifecycle": {"rule": _rules(desired) + [later_rule]},
    }
    # The Coldline rule (declared by the apply variant) is droppable...
    coldline_live = {
        "name": "omi-dev-private-cloud-sync",
        "versioning": {"enabled": True},
        "lifecycle": {"rule": apply_rules},
    }
    assert validate_against_live(desired, coldline_live, allow_rule_removal_of=apply_rules) == []
    # ...but a later live rule the apply never contained still blocks.
    errors = validate_against_live(desired, live, allow_rule_removal_of=apply_rules)
    assert any("drops a rule that is live" in error for error in errors)
    # And the blanket override still exists for operators.
    assert validate_against_live(desired, live, allow_rule_removal=True) == []


def test_regional_apply_and_rollback_are_scoped_to_the_derived_bucket():
    desired = _load("prod-regional.json")
    rollback = _load("prod-regional.rollback.json")
    live = {
        "name": desired["bucket"],
        "location": "US-CENTRAL1",
        "softDeletePolicy": {"retentionDurationSeconds": "604800"},
    }
    assert validate_desired_document(desired) == []
    assert validate_against_live(desired, live) == []
    assert validate_against_live(desired, {**live, "location": "US"}) == [
        "regional preflight requires the us-central1 derived bucket"
    ]
    # David 2026-12-03 kept the live 7-day soft delete on the derived bucket; it is a ceiling,
    # so a stricter explicit policy (0) still passes and a longer or missing one fails.
    assert validate_against_live(desired, {**live, "softDeletePolicy": {"retentionDurationSeconds": "0"}}) == []
    for policy in ({"retentionDurationSeconds": "2592000"}, {}):
        assert validate_against_live(desired, {**live, "softDeletePolicy": policy}) == [
            "regional preflight requires an explicit soft-delete duration of at most 604800 seconds"
        ]
    unsafe = _load("prod-regional.json")
    unsafe["lifecycle"]["rule"].append(
        {"action": {"type": "Delete"}, "condition": {"age": 1, "matchesPrefix": ["syncing/"]}}
    )
    assert validate_desired_document(unsafe)
    assert "regional lifecycle conflicts with the accepted staging retention floor" in validate_against_live(
        unsafe, live
    )
    applied_rules = _rules(desired)
    applied_rules[-1]["condition"]["sizeAboveBytes"] = "131072"
    applied = {**live, "lifecycle": {"rule": applied_rules}}
    desired = _load("prod-regional.json")
    assert validate_against_live(desired, applied, expect_applied=True) == []
    assert validate_against_live(rollback, applied, allow_rule_removal_of=_rules(desired)) == []
    applied_rules.append({"action": {"type": "Delete"}, "condition": {"age": 1, "matchesPrefix": ["audio/"]}})
    assert validate_against_live(rollback, applied, allow_rule_removal_of=_rules(desired))


def test_regional_contract_rejects_extra_delete_or_transition():
    desired = _load("prod-regional.json")
    _rules(desired).append(RETIRED_CHUNKS_DELETE)
    assert validate_desired_document(desired)
    desired = _load("prod-regional.json")
    _rules(desired)[-1]["condition"].pop("sizeAboveBytes")
    assert validate_desired_document(desired)
