#!/usr/bin/env python3
"""Exercise candidate construction against disposable Git histories."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from prepare_mobile_patch import git, prepare


class CandidateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        identity = patch.dict(
            os.environ,
            GIT_AUTHOR_NAME="fixture",
            GIT_AUTHOR_EMAIL="fixture@example.org",
            GIT_COMMITTER_NAME="fixture",
            GIT_COMMITTER_EMAIL="fixture@example.org",
        )
        identity.start()
        self.addCleanup(identity.stop)
        git("init", "-q", "-b", "main")
        self.base = self.commit("app/lib/start.dart", "original")
        self.native = self.commit("app/ios/Runner/AppDelegate.swift")
        self.fix = self.commit("app/lib/start.dart", "fixed")

    def commit(self, name, text="added"):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")
        git("add", "--", name)
        git("commit", "-qm", "test")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        return git("rev-parse", "HEAD").decode().strip()

    def test_omits_intervening_native_code_and_preserves_user_index(self):
        extra = self.commit("app/lib/more.dart")
        Path("app/lib/start.dart").write_text("in progress")
        git("add", "app/lib/start.dart")
        before = git("write-tree")
        result = prepare(self.base, [self.fix, extra])
        self.assertEqual(result, prepare(self.base, [self.fix, extra]))
        self.assertEqual(git("write-tree"), before)
        self.assertEqual(Path("app/lib/start.dart").read_text(), "in progress")
        self.assertEqual(git("show", result["tree"] + ":app/lib/start.dart"), b"fixed\n")
        self.assertEqual(
            git("diff", "--name-only", self.base, result["tree"]).splitlines(),
            [b"app/lib/more.dart", b"app/lib/start.dart"],
        )

    def test_carries_current_release_tooling_but_no_build_inputs(self):
        self.commit("codemagic.yaml", "workflows: new")
        self.commit("app/scripts/shorebird_patch_args.sh", "new patch args")
        self.commit("app/scripts/install_shorebird.sh", "new toolchain")
        tree = prepare(self.base, [self.fix])["tree"]
        self.assertEqual(git("show", tree + ":codemagic.yaml"), b"workflows: new\n")
        self.assertEqual(git("show", tree + ":app/scripts/shorebird_patch_args.sh"), b"new patch args\n")
        self.assertEqual(
            git("diff", "--name-only", self.base, tree).splitlines(),
            [b"app/lib/start.dart", b"app/scripts/shorebird_patch_args.sh", b"codemagic.yaml"],
        )

    def test_engine_pin_test_stays_with_the_store_release_script(self):
        paths = ("app/scripts/shorebird_release.sh", "app/scripts/shorebird_release_test.py")
        for path in paths:
            base = self.commit(path, "store pin")
        fix = self.commit("app/lib/start.dart", "another fix")
        for path in paths:
            self.commit(path, "next release pin")
        tree = prepare(base, [fix])["tree"]
        for path in paths:
            self.assertEqual(git("show", f"{tree}:{path}"), b"store pin\n")

    def test_replaces_stale_release_contracts_on_store_base(self):
        contracts = (
            ".github/scripts/fixtures/codemagic_workflow_contract/v1.json",
            ".github/scripts/test_check_release_process_guards.py",
            ".github/scripts/test_collect_mobile_release_admission.py",
            ".github/scripts/test_verify_mobile_release_admission.py",
            "app/scripts/shorebird_patch_args_test.sh",
        )
        for path in contracts:
            base = self.commit(path, "legacy fixture")
        fix = self.commit("app/lib/start.dart", "another fix")
        for path in contracts:
            self.commit(path, "current fixture")
        tree = prepare(base, [fix])["tree"]
        for path in contracts:
            self.assertEqual(git("show", f"{tree}:{path}"), b"current fixture\n")

    def test_keeps_changelog_but_omits_review_artifacts(self):
        for filename in [
            "app/docs/ux-contract.md",
            ".agent-artifacts/ui-evidence/screen.png",
            "app/changelog/unreleased/example.json",
            "app/test/unit/change_test.dart",
        ]:
            path = Path(filename)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture")
            git("add", filename)
        fix = self.commit("app/lib/extra.dart")
        tree = prepare(self.base, [fix])["tree"]
        self.assertEqual(
            git("diff", "--name-only", self.base, tree).splitlines(),
            [b"app/changelog/unreleased/example.json", b"app/lib/extra.dart", b"app/test/unit/change_test.dart"],
        )

    def test_omits_only_the_wal_custody_document(self):
        doc = "app/lib/services/wals/CUSTODY.md"
        base = self.commit(doc, "store documentation")
        doc_only = self.commit(doc, "docs alone")
        with self.assertRaisesRegex(ValueError, "No Dart runtime change"):
            prepare(base, [doc_only])
        Path(doc).write_text("updated documentation")
        git("add", doc)
        fix = self.commit("app/lib/services/wals/CUSTODY.dart")
        tree = prepare(base, [fix])["tree"]
        self.assertEqual(git("show", f"{tree}:{doc}"), b"store documentation\n")
        self.assertEqual(git("show", f"{tree}:app/lib/services/wals/CUSTODY.dart"), b"added\n")

    def test_omits_the_records_a_flagged_fix_must_change(self):
        records = (
            "backend/docs/feature-flag-registry.md",
            "config/feature-flags.yaml",
            "web/admin/docs/posthog-events.md",
        )

        def write(path, text):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(text)
            git("add", path)

        for path in records:
            write(path, "store copy")
        base = self.commit("app/lib/base.dart")
        for path in records:
            write(path, "new row")
        fix = self.commit("app/lib/flagged.dart")
        tree = prepare(base, [fix])["tree"]
        self.assertEqual(git("diff", "--name-only", base, tree, "--", "app", *records), b"app/lib/flagged.dart\n")
        for lookalike in ("config/feature-flags.yml", "config/other.yaml", "app/config/feature-flags.yaml"):
            with self.subTest(lookalike=lookalike):
                write(lookalike, "unsupported")
                mixed = self.commit("app/lib/start.dart", lookalike)
                with self.assertRaisesRegex(ValueError, "unsupported path"):
                    prepare(base, [mixed])

    def test_rejects_lookalikes_even_with_a_dart_fix(self):
        for name in ("CUSTODY.swift", "CUSTODY.md.kt", "CUSTODY.png", "OTHER.md"):
            with self.subTest(name=name):
                path = Path("app/lib/services/wals") / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("unsupported")
                git("add", str(path))
                mixed = self.commit("app/lib/start.dart", name)
                with self.assertRaisesRegex(ValueError, "unsupported path"):
                    prepare(self.base, [mixed])

    def test_rejects_invalid_sources_and_mixed_changes(self):
        Path("app/lib/start.dart").write_text("mixed")
        git("add", "app/lib/start.dart")
        mixed = self.commit("app/pubspec.yaml")
        link = Path("app/lib/external.dart")
        link.symlink_to("start.dart")
        git("add", str(link))
        symlink = self.commit("app/lib/other.dart")
        for fixes in (
            [],
            [self.fix[:8]],
            ["a" * 40],
            [self.fix, self.fix],
            [self.native],
            [self.fix, self.native],
            [mixed],
            [symlink],
            [self.base],
        ):
            with self.subTest(fixes=fixes), self.assertRaises(ValueError):
                prepare(self.base, fixes)

    def test_rejects_conflicting_or_cancelled_fixes(self):
        revert = self.commit("app/lib/start.dart", "original")
        with self.assertRaises(subprocess.CalledProcessError):
            prepare(self.base, [revert])
        with self.assertRaises(ValueError):
            prepare(self.base, [self.fix, revert])

    def test_branch_has_exact_parent_and_never_moves(self):
        result = prepare(self.base, [self.fix], create_branch=True)
        branch = result["branch"]
        self.assertEqual(git("rev-parse", branch + "^").decode().strip(), self.base)
        self.assertEqual(git("rev-parse", branch + "^{tree}").decode().strip(), result["tree"])
        with self.assertRaises(subprocess.CalledProcessError):
            prepare(self.base, [self.fix], create_branch=True)
        self.assertEqual(git("rev-parse", branch).decode().strip(), result["commit"])
        self.assertEqual(git("branch", "--show-current"), b"main\n")


if __name__ == "__main__":
    unittest.main()
