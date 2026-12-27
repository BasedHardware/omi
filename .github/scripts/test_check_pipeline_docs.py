#!/usr/bin/env python3
"""Tests for check_pipeline_docs.py: one failing fixture per rule, a clean one, and fence handling."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def run_main(self, *argv: str, event: str | None = None) -> tuple[int, str]:
        """Run the CLI on the fixture under one GITHUB_EVENT_NAME, whatever the ambient one is."""
        _git(self.fx.root, "add", "-A")
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_EVENT_NAME"}
        if event is not None:
            env["GITHUB_EVENT_NAME"] = event
        stderr = io.StringIO()
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(docs, "repo_root", return_value=self.fx.root),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(stderr),
        ):
            return docs.main(list(argv)), stderr.getvalue()

    def fill_topic(self, size: int) -> None:
        """live.md at exactly `size` bytes against a 2,000-byte budget (PR ceiling 1,900)."""
        self.fx.write(f"{docs.TOPIC_DIR}/live.md", CLEAN_TOPIC + "x" * (size - len(CLEAN_TOPIC.encode()) - 1) + "\n")

    def test_pr_and_pre_push_stop_at_95_percent_of_a_budget(self) -> None:
        self.fill_topic(1_900)
        for event in (None, "pull_request"):
            self.assertEqual(self.run_main(event=event), (0, ""))
        self.fill_topic(1_901)
        for event in (None, "pull_request"):
            code, message = self.run_main(event=event)
            self.assertEqual(code, 1)
            self.assertIn("1901 bytes exceeds the 95 % PR ceiling of 1900 by 1 (budget 2000)", message)
            self.assertIn("merge-queue composition buffer", message)
            self.assertIn("Trim this doc before pushing", message)

    def test_events_on_composed_trees_use_the_exact_budget(self) -> None:
        events = ("merge_group", "push", "schedule", "workflow_dispatch")
        self.fill_topic(2_000)
        for event in events:
            self.assertEqual(self.run_main(event=event), (0, ""))
        self.fill_topic(2_001)
        for event in events:
            code, message = self.run_main(event=event)
            self.assertEqual(code, 1)
            self.assertIn("2001 bytes exceeds budget of 2000 by 1", message)

    def test_mode_flags_override_the_event(self) -> None:
        self.fill_topic(1_950)
        self.assertEqual(self.run_main("--mode", "hard-cap", event="pull_request")[0], 0)
        self.assertEqual(self.run_main("--strict-hard-cap")[0], 0)
        self.assertEqual(self.run_main("--mode", "pr", event="merge_group")[0], 1)

    def test_pr_ceiling_covers_lines_and_the_index(self) -> None:
        lines = CLEAN_INDEX.count("\n")
        docs.INDEX_BUDGET = (lines, 2_000)
        self.assertEqual(self.run_main("--mode", "hard-cap")[0], 0)
        code, message = self.run_main("--mode", "pr")
        self.assertEqual(code, 1)
        self.assertIn(f"{docs.INDEX}: {lines} lines exceeds the 95 % PR ceiling", message)

    def test_over_the_budget_reports_the_budget_once_in_pr_mode(self) -> None:
        self.fill_topic(2_001)
        code, message = self.run_main("--mode", "pr")
        self.assertEqual(code, 1)
        self.assertIn("2001 bytes exceeds budget of 2000 by 1", message)
        self.assertNotIn("PR ceiling", message)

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
