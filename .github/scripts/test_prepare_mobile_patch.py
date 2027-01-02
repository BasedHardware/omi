#!/usr/bin/env python3
"""Exercise candidate construction against disposable Git histories."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import prepare_mobile_patch
from prepare_mobile_patch import dispatch, git, prepare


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

    def release_branch(self):
        """A store build from a release branch, and a fix that reaches main before that branch does."""
        git("checkout", "-q", "-b", "release")
        store = self.commit("app/lib/release.dart")
        git("checkout", "-q", "main")
        return store, self.commit("app/lib/early.dart")

    def merge_release(self):
        git("merge", "-q", "--no-ff", "-m", "merge release", "release")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        return git("rev-parse", "HEAD").decode().strip()

    def test_store_source_on_a_release_branch_counts_once_main_contains_it(self):
        store, early = self.release_branch()
        with self.assertRaisesRegex(ValueError, "not in origin/main"):
            prepare(store, [early])
        self.merge_release()
        late = self.commit("app/lib/late.dart")
        for fixes, added in (
            ([early], [b"app/lib/early.dart"]),
            ([early, late], [b"app/lib/early.dart", b"app/lib/late.dart"]),
        ):
            with self.subTest(added=added):
                tree = prepare(store, fixes)["tree"]
                self.assertEqual(git("diff", "--name-only", store, tree).splitlines(), added)

    def test_release_branch_does_not_loosen_the_rules_for_fixes(self):
        store, early = self.release_branch()
        merge = self.merge_release()
        late = self.commit("app/lib/late.dart")
        for fixes, reason in (
            ([self.fix], "already contains"),
            ([self.fix, late], "already contains"),
            ([late, early], "merge order"),
            ([early, early], "merge order"),
            ([store], "first-parent"),
        ):
            with self.subTest(reason=reason, fixes=fixes), self.assertRaisesRegex(ValueError, reason):
                prepare(store, fixes)
        # The merge that brings the release branch adds what the store build already has.
        with self.assertRaises(subprocess.CalledProcessError):
            prepare(store, [merge])
        Path("app/lib/more.dart").write_text("mixed")
        git("add", "app/lib/more.dart")
        with self.assertRaisesRegex(ValueError, "unsupported path"):
            prepare(store, [self.commit("app/pubspec.yaml")])

    def test_refuses_when_a_shallow_clone_hides_what_the_store_source_contains(self):
        store, early = self.release_branch()
        self.merge_release()
        Path(".git/shallow").write_text(store + "\n")
        with self.assertRaisesRegex(ValueError, "too shallow"):
            prepare(store, [self.fix])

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
            ".github/scripts/check-release-process-guards.py",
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

    def test_carries_arb_and_generated_dart_together(self):
        arb = Path("app/lib/l10n/app_ar.arb")
        arb.parent.mkdir()
        arb.write_text('{"hello": "مرحبا"}')
        git("add", str(arb))
        dart = "app/lib/l10n/app_localizations_ar.dart"
        fix = self.commit(dart)
        tree = prepare(self.base, [fix])["tree"]
        for path in (arb, dart):
            self.assertEqual(git("show", f"{tree}:{path}"), git("show", f"{fix}:{path}"))

    def test_arb_requires_its_own_generated_locale_in_the_same_fix(self):
        generated = self.commit("app/lib/l10n/app_localizations_ar.dart")
        arb = "app/lib/l10n/app_ar.arb"
        missing = self.commit(arb)
        with self.assertRaisesRegex(ValueError, "app_ar.arb"):
            prepare(self.base, [generated, missing])

        Path(arb).write_text("changed")
        git("add", arb)
        wrong_locale = self.commit("app/lib/l10n/app_localizations_en.dart")
        with self.assertRaisesRegex(ValueError, "app_ar.arb"):
            prepare(missing, [wrong_locale])

    def test_omits_only_the_two_guides_under_the_app_source(self):
        for doc in ("app/lib/services/wals/CUSTODY.md", "app/lib/services/capture/CAPTURE_POLICY.md"):
            with self.subTest(doc=doc):
                base = self.commit(doc, "store documentation")
                doc_only = self.commit(doc, "docs alone")
                with self.assertRaisesRegex(ValueError, "No Dart runtime change"):
                    prepare(base, [doc_only])
                Path(doc).write_text("updated documentation")
                git("add", doc)
                dart = doc.removesuffix(".md") + ".dart"
                fix = self.commit(dart)
                tree = prepare(base, [fix])["tree"]
                self.assertEqual(git("show", f"{tree}:{doc}"), b"store documentation\n")
                self.assertEqual(git("show", f"{tree}:{dart}"), b"added\n")
                other = str(Path(doc).with_name("OTHER.md"))
                Path(other).write_text("unsupported")
                git("add", other)
                mixed = self.commit("app/lib/start.dart", doc)
                with self.assertRaisesRegex(ValueError, "unsupported path"):
                    prepare(base, [mixed])

    def test_omits_the_records_a_fix_must_change(self):
        records = (
            "app/contracts/battery/lint-allowlist.json",
            "backend/docs/feature-flag-registry.md",
            "config/feature-flag-settlements.json",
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
        for lookalike in (
            "config/feature-flags.yml",
            "config/feature-flag-settlements.yaml",
            "config/other.yaml",
            "app/config/feature-flags.yaml",
            "app/contracts/battery/other.json",
            "app/contracts/lint-allowlist.json",
            "app/assets/lint-allowlist.json",
        ):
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


@unittest.skipIf(os.name == "nt", "the dispatch lock needs fcntl")
class DispatchTest(unittest.TestCase):
    A = "release/ota-" + "a" * 12 + "-" + "1" * 12
    B = "release/ota-" + "b" * 12 + "-" + "2" * 12

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runs = []
        self.pending = []
        self.posts = []
        self.clock = 0.0
        self.last_id = 0
        for name, value in (
            ("DISPATCH_LOCK", Path(tmp.name) / "cache/lock"),
            ("gh_api", self.gh_api),
            ("time", self),
        ):
            patcher = patch.object(prepare_mobile_patch, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # The clock the script reads: sleeping lets GitHub catch up.
    def monotonic(self):
        return self.clock

    def time(self):
        return 1_000_000 + self.clock

    def sleep(self, seconds):
        self.clock += seconds
        self.runs += self.pending
        self.pending = []

    def run_row(self, branch, status="in_progress"):
        self.last_id += 1
        number = self.last_id
        return {"id": number, "head_branch": branch, "head_sha": "c" * 40, "status": status, "html_url": f"run/{number}"}

    def gh_api(self, *args):
        self.assertNotIn("cancel", " ".join(args))
        if "POST" not in args:
            return json.dumps({"workflow_runs": self.runs}).encode()
        self.posts.append(args[-1].removeprefix("ref="))
        self.pending.append(self.run_row(self.posts[-1], "queued"))  # accepted, not listed yet
        return b""

    def test_refuses_while_another_rehearsal_is_queued_or_running(self):
        for status in ("queued", "in_progress", "waiting", "pending", "requested"):
            with self.subTest(status=status):
                self.runs = [self.run_row(self.A, status)]
                with self.assertRaisesRegex(ValueError, r"slot is taken by run/\d"):
                    dispatch(self.B)
        self.assertEqual(self.posts, [])

    def test_finished_rehearsals_and_main_runs_leave_the_slot_free(self):
        self.runs = [self.run_row(self.A, "completed"), self.run_row("main"), self.run_row(None)]
        self.assertEqual(dispatch(self.B), {"branch": self.B, "commit": "c" * 40, "run": "run/4"})
        self.assertEqual(self.posts, [self.B])

    def test_a_dispatch_seconds_later_sees_the_first_one(self):
        # GitHub accepts a dispatch before it lists the run.
        dispatch(self.A)
        with self.assertRaisesRegex(ValueError, "slot is taken"):
            dispatch(self.B)
        self.assertEqual(self.posts, [self.A])

    def test_simultaneous_dispatches_on_one_host_start_one_run(self):
        def attempt(branch):
            try:
                return dispatch(branch)["branch"]
            except ValueError:
                return None

        with ThreadPoolExecutor(4) as pool:
            started = [name for name in pool.map(attempt, [self.A, self.B] * 4) if name]
        self.assertEqual(len(started), 1)
        self.assertEqual(self.posts, started)

    def test_waits_for_the_slot_then_dispatches(self):
        self.runs = [self.run_row(self.A)]
        tick = self.sleep

        def finish_later(seconds):
            tick(seconds)
            if self.clock >= 180:
                self.runs[0]["status"] = "completed"

        with patch.object(self, "sleep", finish_later):
            self.assertEqual(dispatch(self.B, wait_minutes=10)["branch"], self.B)
        self.assertGreaterEqual(self.clock, 180)

    def test_gives_up_at_the_deadline_without_dispatching(self):
        self.runs = [self.run_row(self.A)]
        with self.assertRaisesRegex(ValueError, "Nothing was dispatched"):
            dispatch(self.B, wait_minutes=5)
        self.assertEqual((self.posts, self.clock), ([], 300))

    def test_an_unlisted_run_is_reported_and_not_dispatched_twice(self):
        with patch.object(self, "sleep", lambda seconds: None):
            with self.assertRaisesRegex(ValueError, "Look for it before dispatching again"):
                dispatch(self.A)
            # The next caller has the lock but still finds the slot taken.
            for branch in (self.A, self.B):
                with self.assertRaisesRegex(ValueError, "GitHub has not listed"):
                    dispatch(branch)
        self.assertEqual(self.posts, [self.A])
        # If no run ever appeared, the slot frees itself.
        self.pending = []
        self.clock += 600
        self.assertEqual(dispatch(self.B)["branch"], self.B)

    def failing_post(self, message, *, accepted):
        def gh_api(*args):
            if "POST" not in args:
                return self.gh_api(*args)
            if accepted:
                self.gh_api(*args)
            raise subprocess.CalledProcessError(1, "gh", stderr=message)

        return patch.object(prepare_mobile_patch, "gh_api", gh_api)

    def test_a_lost_reply_to_an_accepted_dispatch_still_finds_the_run(self):
        with self.failing_post(b"gh: Server Error (HTTP 502)", accepted=True):
            self.assertEqual(dispatch(self.A)["run"], "run/1")
        self.assertEqual(self.posts, [self.A])

    def test_a_lost_reply_without_a_run_keeps_the_slot_taken(self):
        with self.failing_post(b"connection reset by peer", accepted=False):
            with self.assertRaisesRegex(ValueError, "Look for it before dispatching again"):
                dispatch(self.A)
        with self.assertRaisesRegex(ValueError, "GitHub has not listed"):
            dispatch(self.A)

    def test_a_refused_dispatch_leaves_the_slot_free(self):
        with self.failing_post(b"gh: No ref found (HTTP 422)", accepted=False):
            with self.assertRaises(subprocess.CalledProcessError):
                dispatch(self.A)
        self.assertEqual(dispatch(self.B)["branch"], self.B)

    def test_a_failed_read_after_dispatch_does_not_hide_the_run(self):
        answer = self.gh_api
        failures = iter([False, False, True])

        def flaky(*args):
            if next(failures, False):
                raise subprocess.CalledProcessError(1, "gh")
            return answer(*args)

        with patch.object(prepare_mobile_patch, "gh_api", flaky):
            self.assertEqual(dispatch(self.A)["run"], "run/1")

    def test_rejects_other_branches(self):
        for branch in ("main", "release/ota-", "release/ota-hotfix", self.A + "/x"):
            with self.subTest(branch=branch), self.assertRaisesRegex(ValueError, "release/ota"):
                dispatch(branch)


if __name__ == "__main__":
    unittest.main()
