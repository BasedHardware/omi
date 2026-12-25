#!/usr/bin/env python3
"""Unit tests for the unbounded Firestore collection scan AST lint."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_unbounded_firestore_scans as lint  # noqa: E402


class UnboundedFirestoreScansTest(unittest.TestCase):
    def test_detects_direct_unbounded_users_and_conversations_streams(self) -> None:
        src = (
            "def job(db):\n"
            "    list(db.collection('users').stream())\n"
            "    list(db.collection('conversations').select(['id']).stream())\n"
        )
        findings = lint.scan_source("backend/utils/job.py", src)
        self.assertEqual([(f.line, f.collection, f.function) for f in findings], [(2, "users", "job"), (3, "conversations", "job")])

    def test_detects_variable_bound_and_collection_group_unbounded_streams(self) -> None:
        src = (
            "def job(client, uid):\n"
            "    col = client.collection('users').document(uid).collection('conversations')\n"
            "    for _ in col.stream():\n"
            "        pass\n"
            "    for _ in client.collection_group('conversations').stream():\n"
            "        pass\n"
            "    bounded = col.where('discarded', '==', False)\n"
            "    for _ in bounded.stream():\n"
            "        pass\n"
        )
        findings = lint.scan_source("backend/utils/job.py", src)
        self.assertEqual([(f.line, f.collection) for f in findings], [(3, "conversations"), (5, "conversations")])

    def test_bounded_where_or_limit_passes(self) -> None:
        src = (
            "def job(db, uid):\n"
            "    list(db.collection('users').where('active', '==', True).stream())\n"
            "    list(db.collection('conversations').limit(50).stream())\n"
            "    list(db.collection('users').document(uid).collection('conversations').where('x', '==', 1).stream())\n"
            "    list(db.collection_group('conversations').where('status', '==', 'done').stream())\n"
        )
        self.assertEqual(lint.scan_source("backend/utils/job.py", src), [])

    def test_subcollection_under_user_doc_conversations_unbounded_detected(self) -> None:
        src = (
            "def job(db, uid):\n"
            "    list(db.collection('users').document(uid).collection('conversations').stream())\n"
        )
        findings = lint.scan_source("backend/utils/job.py", src)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].collection, "conversations")

    def test_allow_full_scan_comment_exempts_only_target_statement(self) -> None:
        src = (
            "def job(db):\n"
            "    # allow-full-scan: SCA-9999 2M/day budget\n"
            "    list(db.collection('users').stream())\n"
            "    list(db.collection('conversations').stream())  # allow-full-scan: SCA-9999\n"
            "    list(db.collection('conversations').stream())\n"
        )
        findings = lint.scan_source("backend/utils/job.py", src)
        self.assertEqual([(f.line, f.collection) for f in findings], [(5, "conversations")])

    def test_other_collections_ignored(self) -> None:
        src = "def job(db):\n    list(db.collection('plugins_data').stream())\n"
        self.assertEqual(lint.scan_source("backend/utils/job.py", src), [])


if __name__ == "__main__":
    unittest.main()
