import json
from pathlib import Path

import pytest

from scripts.validate_storage_lifecycle import (
    LEGACY_DELETE_RULES,
    PROTECTED_AUDIO_PREFIXES,
    RAW_CAPTURE_PREFIXES,
    RAW_COLDLINE_RULE,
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
    for name in APPLY_FILES + ROLLBACK_FILES:
        for rule in _rules(_load(name)):
            if rule["action"]["type"] != "Delete":
                continue
            prefixes = rule["condition"].get("matchesPrefix")
            assert prefixes, f"{name}: unscoped Delete rule"
            for prefix in prefixes:
                for protected in PROTECTED_AUDIO_PREFIXES:
                    assert not prefix.startswith(protected), f"{name}: {prefix} overlaps {protected}"
                    assert not protected.startswith(prefix), f"{name}: {prefix} overlaps {protected}"


def test_apply_files_declare_expected_coldline_rules():
    for name in APPLY_FILES:
        set_class = [
            r
            for r in _rules(_load(name))
            if r["action"]["type"] == "SetStorageClass" and r["action"]["storageClass"] == "COLDLINE"
        ]
        if name == "prod-regional.json":
            # omi-audio-derived-uc1 holds derived renditions only (canonical_regional_bucket()
            # rejects BUCKET_AUDIO_DERIVED and raw-* stays in omi-private-cloud-sync).
            assert len(set_class) == 1, name
            assert set_class[0]["condition"]["age"] == 30
            assert set_class[0]["condition"]["matchesPrefix"] == ["chunks/"]
        else:
            assert len(set_class) == 2, name
            assert [r["condition"]["matchesPrefix"] for r in set_class] == [
                ["chunks/"],
                list(RAW_CAPTURE_PREFIXES),
            ], name
            assert all(r["condition"]["age"] == 30 for r in set_class), name
            assert set_class[1] == RAW_COLDLINE_RULE, name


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


def test_prod_rollback_reverts_size_floor_and_drops_only_raw_coldline():
    desired = _load("prod.json")
    before = _load("prod.rollback.json")
    desired_rules, before_rules = _rules(desired), _rules(before)
    assert RETIRED_CHUNKS_DELETE not in desired_rules
    assert RETIRED_CHUNKS_DELETE not in before_rules
    assert desired_rules[1]["condition"].pop("sizeAboveBytes") == 131072
    dropped = [rule for rule in desired_rules if rule not in before_rules]
    assert dropped == [RAW_COLDLINE_RULE]
    assert [rule["action"]["type"] for rule in dropped] == ["SetStorageClass"]
    remaining = [rule for rule in desired_rules if rule != RAW_COLDLINE_RULE]
    assert remaining == before_rules


def test_prod_live_check_rejects_retention_drift_and_accepts_only_size_floor():
    desired = _load("prod.json")
    before = _load("prod.rollback.json")
    # Ordered rule set from the Nov 24 production describe at metageneration 34.
    live = {
        "name": "omi-private-cloud-sync",
        "metageneration": "34",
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
    live["lifecycle"] = desired["lifecycle"]
    assert validate_against_live(before, live) == []
    live["lifecycle"]["rule"][1]["condition"]["sizeAboveBytes"] = "131072"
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


def test_dev_rollback_only_drops_coldline():
    apply_rules = _rules(_load("development.json"))
    rollback_rules = _rules(_load("development.rollback.json"))
    assert all(rule["action"]["type"] == "Delete" for rule in rollback_rules)
    assert all(rule in apply_rules for rule in rollback_rules)
    dropped = [rule for rule in apply_rules if rule not in rollback_rules]
    assert [rule["action"]["type"] for rule in dropped] == ["SetStorageClass", "SetStorageClass"]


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


@pytest.mark.parametrize("prefix", ("raw-live/", "raw-sync/", "raw-mobile-batch/", "raw-"))
def test_delete_rule_on_raw_capture_prefixes_is_rejected(prefix):
    errors = validate_desired_document(
        {
            "bucket": "omi-dev-private-cloud-sync",
            "project": "based-hardware-dev",
            "lifecycle": {
                "rule": [{"action": {"type": "Delete"}, "condition": {"age": 365, "matchesPrefix": [prefix]}}]
            },
        }
    )
    assert any("can match 'raw-" in error for error in errors), errors


def test_duplicate_coldline_prefix_scope_is_rejected():
    document = _load("development.json")
    document["lifecycle"]["rule"].append(RAW_COLDLINE_RULE)
    errors = validate_desired_document(document)
    assert any("duplicates SetStorageClass prefix scope" in error for error in errors), errors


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
