#!/usr/bin/env python3
"""Behavioral tests for the Python+Go paired-patch check, over real Git commits."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

import check_dual_backend_paired_patch as check

PY = "backend/routers/conversations.py"
GO = "backend-go/internal/api/conversations/unit.go"
PY_BASE = """router = APIRouter()


@router.get('/v1/conversations')
def list_conversations():
    return 1


@router.delete('/v1/conversations/{conversation_id}')
def delete_conversation():
    return 2
"""
GO_BASE = 'package conversations\n\nconst list = "/v1/conversations"\n'


class PairedPatchTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        check.git("init", "-q")
        self.base = self.commit({PY: PY_BASE, GO: GO_BASE})

    def commit(self, files: dict[str, str | None]) -> str:
        for name, text in files.items():
            path = self.root / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        check.git("add", "-A")
        check.git(
            "-c", "user.email=t@example.invalid", "-c", "user.name=T", "-c", "core.hooksPath=/dev/null",
            "commit", "-qm", "change",
        )  # fmt: skip
        return check.git("rev-parse", "HEAD").strip()

    def run_check(self, files: dict[str, str | None], body: str = "") -> tuple[int, str]:
        head = self.commit(files)
        (self.root / ".git/body").write_text(body, encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = check.main(["--base", self.base, "--head", head, "--pr-body-file", ".git/body"])
        return code, out.getvalue()

    def paired(self) -> dict[str, str | None]:
        return {PY: PY_BASE.replace("return 1", "return 3"), GO: GO_BASE + "// changed\n"}

    def test_python_only_edit_passes(self) -> None:
        self.assertEqual(self.run_check({PY: PY_BASE.replace("return 1", "return 3")})[0], 0)

    def test_go_only_edit_passes(self) -> None:
        self.assertEqual(self.run_check({GO: GO_BASE + "// changed\n"})[0], 0)

    def test_paired_edit_fails_and_names_the_ruling(self) -> None:
        code, output = self.run_check(self.paired(), "DUAL_BACKEND_REASON:\n\nnext section\n")
        self.assertEqual(code, 1)
        self.assertIn("R-20261230-02", output)
        self.assertIn("conversations", output)

    def test_paired_edit_with_reason_passes(self) -> None:
        self.assertEqual(self.run_check(self.paired(), "x\r\nDUAL_BACKEND_REASON: shared wire field\r\n")[0], 0)

    def test_graduation_deleting_a_python_route_passes(self) -> None:
        graduated = PY_BASE.split("\n\n@router.delete")[0].replace("return 1", "return 3")
        self.assertEqual(self.run_check({PY: graduated, GO: GO_BASE + "// changed\n"})[0], 1)
        graduated = PY_BASE.split("\n\n@router.delete")[0]
        self.assertEqual(self.run_check({PY: graduated, GO: GO_BASE + "// changed\n"})[0], 0)

    def test_changed_helper_counts_for_its_file(self) -> None:
        self.base = self.commit({PY: PY_BASE + "\n\ndef _shape():\n    return 1\n"})
        files = {PY: PY_BASE + "\n\ndef _shape():\n    return 2\n", GO: GO_BASE + "// changed\n"}
        self.assertEqual(self.run_check(files)[0], 1)

    def test_go_paths_joined_to_a_version_prefix_count(self) -> None:
        files = {
            "backend/routers/apps.py": "@router.post('/v1/apps/enable')\ndef enable():\n    return 1\n",
            "backend-go/internal/api/appswrite/unit.go": (
                'package a\n\nvar p = "/v1/" + path\nvar r = route("POST", "apps/enable", "enable")\n'
            ),
        }
        self.assertEqual(self.run_check(files)[0], 1)

    def test_deleted_router_file_with_go_edit_passes(self) -> None:
        self.assertEqual(self.run_check({PY: None, GO: GO_BASE + "// changed\n"})[0], 0)

    def test_different_domains_pass(self) -> None:
        goals = "backend-go/internal/api/goals/unit.go"
        files = {PY: PY_BASE.replace("return 1", "return 3"), goals: 'package goals\n\nconst p = "/v1/goals"\n'}
        self.assertEqual(self.run_check(files)[0], 0)

    def test_router_prefix_and_helper_package_share_a_domain(self) -> None:
        files = {
            "backend/routers/auth.py": 'router = APIRouter(\n    prefix="/v1/auth",\n)\n',
            "backend-go/internal/api/authsession/unit.go": 'package a\n\nconst p = "GET /v1/auth/token"\n',
        }
        files["backend-go/internal/api/authsession/rules/r.go"] = "package rules\n"
        self.assertEqual(self.run_check(files)[0], 1)

    def test_go_tests_and_generated_files_do_not_count(self) -> None:
        files = {
            PY: PY_BASE.replace("return 1", "return 3"),
            "backend-go/internal/api/conversations/unit_test.go": "package conversations\n",
            "backend-go/internal/api/conversations/tables_gen.go": "package conversations\n",
        }
        self.assertEqual(self.run_check(files)[0], 0)


if __name__ == "__main__":
    unittest.main()
