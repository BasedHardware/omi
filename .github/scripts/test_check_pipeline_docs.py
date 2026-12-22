#!/usr/bin/env python3
"""Tests for check_pipeline_docs.py: one failing fixture per rule, a clean one, and fence handling."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check_pipeline_docs.py")
SPEC = importlib.util.spec_from_file_location("check_pipeline_docs", SCRIPT)
assert SPEC and SPEC.loader
docs = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = docs
SPEC.loader.exec_module(docs)

# Built by concatenation so this tracked file never holds a literal anchor the real check would scan.
INDEX_NAME = "listen_pusher_pipeline" + ".mdx"
CLEAN_INDEX = (
    "# Listen + Pusher Pipeline\n\n"
    "[Live](listen_pusher_pipeline/live.md)\n\n"
    "## 6. Event Wire Protocol\n\n"
    "See [the live contract](listen_pusher_pipeline/live.md#soniox-idle-transport).\n"
)
CLEAN_TOPIC = (
    "# Live\n\n"
    f"Part of the [pipeline](../{INDEX_NAME}).\n\n"
    "## Soniox idle transport\n\n"
    "```bash\n# not a heading\n```\n\n"
    "Runbook: [rollback](../runbooks/rollback.md).\n"
)


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class Fixture:
    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _git(self.root, "init", "-q")
        self.write(docs.INDEX, CLEAN_INDEX)
        self.write(f"{docs.TOPIC_DIR}/live.md", CLEAN_TOPIC)
        self.write("backend/docs/runbooks/rollback.md", "# Rollback\n")
        self.write(f"{docs.CHANGES_DIR}/README.md", "# notes\n")

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def errors(self) -> list[str]:
        _git(self.root, "add", "-A")
        return docs.check(self.root)

    def close(self) -> None:
        self._tmp.cleanup()


class PipelineDocsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.saved = dict(docs.TOPIC_BUDGETS), docs.INDEX_BUDGET
        docs.TOPIC_BUDGETS.clear()
        docs.TOPIC_BUDGETS["live.md"] = (50, 2_000)
        docs.INDEX_BUDGET = (50, 2_000)
        self.fx = Fixture()

    def tearDown(self) -> None:
        docs.TOPIC_BUDGETS.clear()
        docs.TOPIC_BUDGETS.update(self.saved[0])
        docs.INDEX_BUDGET = self.saved[1]
        self.fx.close()

    def assertOneError(self, needle: str) -> None:
        errors = self.fx.errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(needle, errors[0])

    def test_clean_fixture_passes(self) -> None:
        self.assertEqual(self.fx.errors(), [])

    def test_index_over_budget_fails(self) -> None:
        docs.INDEX_BUDGET = (3, 2_000)
        self.assertOneError("lines exceeds budget of 3")

    def test_topic_over_budget_fails(self) -> None:
        docs.TOPIC_BUDGETS["live.md"] = (50, 100)
        size = len(CLEAN_TOPIC.encode())
        self.assertOneError(f"{size} bytes exceeds budget of 100 by {size - 100}")

    def test_sparse_checkout_with_unmaterialized_docs_is_not_fully_checked_out(self) -> None:
        """Stage 1 fast preflights materialize only changed paths; the check must skip, not fail."""
        self.fx.errors()
        self.assertTrue(docs.fully_checked_out(self.fx.root))
        _git(self.fx.root, "update-index", "--skip-worktree", docs.INDEX)
        (self.fx.root / docs.INDEX).unlink()
        self.assertFalse(docs.fully_checked_out(self.fx.root))

    def test_success_names_the_topic_with_least_headroom(self) -> None:
        """#29304: a 253-byte overage surfaced only after main moved; show the margin up front."""
        docs.TOPIC_BUDGETS["live.md"] = (50, 1_000)
        self.fx.write(f"{docs.TOPIC_DIR}/wide.md", f"# Wide\n\nPart of the [pipeline](../{INDEX_NAME}).\n")
        docs.TOPIC_BUDGETS["wide.md"] = (50, 5_000)
        self.assertEqual(
            docs.tightest_headroom(self.fx.root),
            f"{docs.TOPIC_DIR}/live.md has {1_000 - len(CLEAN_TOPIC.encode())} bytes left of 1000",
        )

    def test_topic_without_budget_row_fails(self) -> None:
        self.fx.write(f"{docs.TOPIC_DIR}/extra.md", "# Extra\n")
        self.fx.write(docs.INDEX, CLEAN_INDEX + "[Extra](listen_pusher_pipeline/extra.md)\n")
        self.assertOneError("no TOPIC_BUDGETS row")

    def test_budget_row_without_file_fails(self) -> None:
        docs.TOPIC_BUDGETS["gone.md"] = (10, 100)
        self.assertOneError("row has no file")

    def test_topic_missing_from_index_fails(self) -> None:
        docs.TOPIC_BUDGETS["extra.md"] = (10, 100)
        self.fx.write(f"{docs.TOPIC_DIR}/extra.md", "# Extra\n")
        self.assertOneError("does not link topic doc")

    def test_broken_index_link_fails(self) -> None:
        self.fx.write(docs.INDEX, CLEAN_INDEX + "[gone](runbooks/missing.md)\n")
        self.assertOneError("does not resolve to a tracked path")

    def test_textual_anchor_to_missing_heading_fails(self) -> None:
        self.fx.write("config/flags.yaml", f"notes: see backend/docs/{INDEX_NAME}#no-such-heading\n")
        self.assertOneError("anchor #no-such-heading is not a heading in " + docs.INDEX)

    def test_textual_anchor_to_topic_heading_passes(self) -> None:
        self.fx.write("config/flags.yaml", "notes: backend/docs/listen_pusher_pipeline/live.md#soniox-idle-transport\n")
        self.assertEqual(self.fx.errors(), [])

    def test_textual_anchor_to_missing_topic_fails(self) -> None:
        self.fx.write("config/flags.yaml", "notes: backend/docs/listen_pusher_pipeline/nope.md#x\n")
        self.assertOneError("names a pipeline doc that does not exist")

    def test_change_note_relative_anchor_must_resolve(self) -> None:
        self.fx.write(f"{docs.CHANGES_DIR}/2026-12-01-a.md", "See [live](../live.md#retired-heading).\n")
        self.assertOneError("anchor #retired-heading is not a heading")

    def test_topic_relative_link_must_resolve(self) -> None:
        self.fx.write(f"{docs.TOPIC_DIR}/live.md", CLEAN_TOPIC + "[x](../runbooks/missing.md)\n")
        self.assertOneError("does not resolve to a tracked path")

    def test_code_fenced_hash_line_is_not_a_heading(self) -> None:
        self.fx.write(docs.INDEX, CLEAN_INDEX + "[bad](listen_pusher_pipeline/live.md#not-a-heading)\n")
        self.assertOneError("anchor #not-a-heading is not a heading")
        self.assertNotIn("not-a-heading", docs.heading_slugs(CLEAN_TOPIC))
        self.assertIn("soniox-idle-transport", docs.heading_slugs(CLEAN_TOPIC))

    def test_duplicate_headings_get_numbered_slugs(self) -> None:
        self.assertEqual(docs.heading_slugs("## A\n## A\n## `B` + C\n"), {"a", "a-1", "b--c"})


if __name__ == "__main__":
    unittest.main()
