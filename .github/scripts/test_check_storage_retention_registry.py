#!/usr/bin/env python3
"""Unit tests for .github/scripts/check_storage_retention_registry.py (Footgun Class 7)."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_storage_retention_registry as mod  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]

SAMPLE_REGISTRY = """schema_version: 1

firestore_collections:
  users: {"retention_class": "user_data", "notes": "Canonical users"}
  bookkeeping_leases: {"retention_class": "internal_ttl:14d", "notes": "Short-lived leases"}

gcs_prefixes:
  merged/: {"retention_class": "internal_ttl:3d", "notes": "Merged audio cache"}
  archive-staging/: {"retention_class": "coldline:60d", "notes": "Coldline staging"}
"""


class StorageRetentionRegistryTest(unittest.TestCase):
    def test_committed_registry_is_valid_and_covers_existing_lifecycle_prefixes(self) -> None:
        reg_path = REPO_ROOT / mod.REGISTRY_REL
        self.assertTrue(reg_path.is_file(), f"missing {mod.REGISTRY_REL}")
        registry = mod.parse_registry_yaml(reg_path.read_text(encoding="utf-8"))
        self.assertEqual(mod.validate_registry(registry), [])

        lifecycle_dir = REPO_ROOT / "backend/deploy/storage-lifecycle"
        existing_prefixes: set[str] = set()
        for json_file in sorted(lifecycle_dir.glob("*.json")):
            existing_prefixes.update(mod.extract_gcs_prefixes(json_file.read_text(encoding="utf-8")))
        missing = sorted(existing_prefixes - set(registry["gcs_prefixes"]))
        self.assertEqual(missing, [], f"existing lifecycle prefixes missing from registry: {missing}")

    def test_retention_class_grammar(self) -> None:
        for valid in ("user_data", "internal_ttl:1d", "internal_ttl:30d", "coldline:60d"):
            self.assertTrue(mod.is_valid_retention_class(valid), valid)
        for invalid in ("", "internal_ttl:0d", "coldline:0d", "internal_ttl:30", "forever", "archive:90d"):
            self.assertFalse(mod.is_valid_retention_class(invalid), invalid)

    def test_extracts_firestore_literals_constants_and_fstrings(self) -> None:
        src = """
AUDIT_COLL = "new_audit_table"
CONST_SUB = "interpolated_const_table"
def f(db, uid):
    db.collection("users").document(uid).collection("unregistered_queue")
    db.collection(AUDIT_COLL)
    db.collection_group("sub_bookkeeping")
    db.collection(f"users/{uid}/fstring_table")
    db.collection(f"users/{uid}/{CONST_SUB}")
"""
        found = mod.extract_firestore_collections(src)
        self.assertEqual(
            found,
            {
                "users",
                "unregistered_queue",
                "new_audit_table",
                "sub_bookkeeping",
                "fstring_table",
                "interpolated_const_table",
            },
        )

    def test_blocks_unregistered_new_firestore_collection_and_grandfathers_existing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "backend/config").mkdir(parents=True)
            (root / "backend/database").mkdir(parents=True)
            (root / mod.REGISTRY_REL).write_text(SAMPLE_REGISTRY, encoding="utf-8")

            db_file = root / "backend/database/foo.py"
            db_file.write_text(
                'def write(db):\n    db.collection("legacy_unlisted")\n    db.collection("brand_new_unttled")\n',
                encoding="utf-8",
            )
            base_map = {
                "backend/database/foo.py": 'def write(db):\n    db.collection("legacy_unlisted")\n',
            }
            errors = mod.check_changes(
                root,
                ["backend/database/foo.py"],
                base_reader=lambda rel: base_map.get(rel),
            )
            self.assertEqual(len(errors), 1)
            self.assertIn("brand_new_unttled", errors[0])
            self.assertNotIn("legacy_unlisted", errors[0])

    def test_allows_registered_new_firestore_collection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "backend/config").mkdir(parents=True)
            (root / "backend/database").mkdir(parents=True)
            (root / mod.REGISTRY_REL).write_text(SAMPLE_REGISTRY, encoding="utf-8")

            db_file = root / "backend/database/leases.py"
            db_file.write_text('def claim(db):\n    db.collection("bookkeeping_leases")\n', encoding="utf-8")
            errors = mod.check_changes(
                root,
                ["backend/database/leases.py"],
                base_reader=lambda _rel: None,
            )
            self.assertEqual(errors, [])

    def test_blocks_unregistered_new_gcs_prefix_and_allows_registered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "backend/config").mkdir(parents=True)
            (root / "backend/deploy/storage-lifecycle").mkdir(parents=True)
            (root / mod.REGISTRY_REL).write_text(SAMPLE_REGISTRY, encoding="utf-8")

            lc_file = root / "backend/deploy/storage-lifecycle/prod.json"
            lc_file.write_text(
                json.dumps(
                    {
                        "lifecycle": {
                            "rule": [
                                {"action": {"type": "Delete"}, "condition": {"age": 3, "matchesPrefix": ["merged/"]}},
                                {
                                    "action": {"type": "SetStorageClass", "storageClass": "COLDLINE"},
                                    "condition": {"age": 60, "matchesPrefix": ["archive-staging/", "mystery-dumps/"]},
                                },
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            errors = mod.check_changes(
                root,
                ["backend/deploy/storage-lifecycle/prod.json"],
                base_reader=lambda _rel: json.dumps(
                    {"lifecycle": {"rule": [{"condition": {"matchesPrefix": ["merged/"]}}]}}
                ),
            )
            self.assertEqual(len(errors), 1)
            self.assertIn("mystery-dumps/", errors[0])
            self.assertNotIn("archive-staging/", errors[0])

    def test_moved_or_reused_preexisting_collection_stays_grandfathered_repo_wide(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "backend/config").mkdir(parents=True)
            (root / "backend/database").mkdir(parents=True)
            (root / mod.REGISTRY_REL).write_text(SAMPLE_REGISTRY, encoding="utf-8")

            # A brand-new file reusing a pre-existing repo-wide unlisted collection
            # (e.g., after git mv or cross-module reuse) must stay grandfathered.
            moved_file = root / "backend/database/support_v2.py"
            moved_file.write_text('def read(db):\n    db.collection("supportData")\n', encoding="utf-8")
            errors = mod.check_changes(
                root,
                ["backend/database/support_v2.py"],
                base_collections={"supportData", "users"},
            )
            self.assertEqual(errors, [])

    def test_rejects_invalid_retention_class_in_registry_and_cli_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "backend/config").mkdir(parents=True)
            bad_reg = root / mod.REGISTRY_REL
            bad_reg.write_text(
                'schema_version: 1\nfirestore_collections:\n  bad_table: {"retention_class": "internal_ttl:0d"}\ngcs_prefixes:\n',
                encoding="utf-8",
            )
            changed = root / "changed.txt"
            changed.write_text(f"{mod.REGISTRY_REL}\n", encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = mod.main(["--root", str(root), "--changed-files", str(changed)])
            self.assertEqual(code, 1)
            self.assertIn("bad_table", err.getvalue())
            self.assertIn("invalid retention_class", err.getvalue())


class OwnerDeclarationTest(unittest.TestCase):
    REGISTRY = {"firestore_collections": {"declared": {"owner": "doc_id"}, "backlog": {"owner": "unreviewed"}}}

    def _tree(self, tmp: str, source: str) -> Path:
        database = Path(tmp) / "backend" / "database"
        database.mkdir(parents=True)
        (database / "store.py").write_text(source, encoding="utf-8")
        return Path(tmp)

    def test_an_undeclared_root_collection_fails_and_a_subcollection_does_not(self) -> None:
        source = (
            "NAME = 'by_constant'\n"
            "db.collection('declared').document(uid).collection('nested')\n"
            "client.collection(NAME)\n"
            "get_firestore_client().collection('by_call')\n"
            "client.document('by_path/row/nested/row')\n"
            "db.document(f'by_template/{uid}')\n"
            "db.document(f'declared/{uid}/nested/row')\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            errors = mod.check_owners(self._tree(tmp, source), self.REGISTRY, None)
        self.assertEqual(
            [error.split("'")[1] for error in errors], ['by_call', 'by_constant', 'by_path', 'by_template'], errors
        )

    def test_unreviewed_is_a_closed_backlog(self) -> None:
        before = 'firestore_collections:\n  declared: {"owner": "doc_id"}\n'
        with tempfile.TemporaryDirectory() as tmp:
            errors = mod.check_owners(self._tree(tmp, ""), self.REGISTRY, before)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("'backlog'", errors[0])

if __name__ == "__main__":
    unittest.main()
