#!/usr/bin/env python3
"""Behavioral tests for the parity judge / judged code separation check."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import check_oracle_judge_separation as check

HANDLER = "backend-go/internal/api/edge/routes.go"


def run(*paths: str) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        changed = Path(tmp) / "changed"
        changed.write_text("".join(f"{path}\n" for path in paths), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            return check.main(["--changed-files", str(changed)])


class OracleJudgeSeparationTests(unittest.TestCase):
    def test_judge_with_handler_or_adapter_fails(self) -> None:
        for judge in (
            "backend-go/cmd/apidreplay/replay.go",
            "backend-go/cmd/apidreplay/replay_test.go",
            "backend-go/parity/port_goldens/snapshot.py",
            "backend-go/parity/port_goldens/test_harness.py",
        ):
            for judged in (HANDLER, "backend-go/internal/adapters/userstore/store.go"):
                with self.subTest(judge=judge, judged=judged):
                    self.assertEqual(run(judge, judged), 1)

    def test_either_side_alone_passes(self) -> None:
        self.assertEqual(run("backend-go/parity/port_goldens/snapshot.py", "backend-go/cmd/apidreplay/state_test.go"), 0)
        self.assertEqual(run(HANDLER, "backend-go/internal/api/edge/routes_test.go"), 0)

    def test_new_route_coverage_travels_with_its_handler(self) -> None:
        self.assertEqual(
            run(
                HANDLER,
                "backend-go/parity/corpus/edge/case.json",
                "backend-go/parity/port_goldens/units.json",
                "backend-go/cmd/apidreplay/updates_test.go",
                "backend-go/cmd/apidreplay/testdata/users/case.json",
            ),
            0,
        )

    def test_judge_files_exist(self) -> None:
        root = Path(__file__).resolve().parents[2]
        missing = [path for path in check.JUDGE_FILES if not (root / path).is_file()]
        self.assertEqual(missing, [], "a renamed judge file would silently leave the fence")


if __name__ == "__main__":
    unittest.main()
