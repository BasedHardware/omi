#!/usr/bin/env python3
"""Unit tests for mobile changelog tooling and its PR/push gate (stdlib unittest)."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timezone
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location("mobile_changelog", Path(__file__).with_name("mobile-changelog.py"))
changelog = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(changelog)

_CHECK_SPEC = importlib.util.spec_from_file_location(
    "check_mobile_changelog", Path(__file__).with_name("check-mobile-changelog.py")
)
checker = importlib.util.module_from_spec(_CHECK_SPEC)
_CHECK_SPEC.loader.exec_module(checker)


@contextlib.contextmanager
def patched_changelog_dirs():
    with tempfile.TemporaryDirectory() as tmp:
        unreleased = Path(tmp) / "unreleased"
        releases = Path(tmp) / "releases"
        unreleased.mkdir()
        releases.mkdir()
        with (
            unittest.mock.patch.object(changelog, "UNRELEASED_DIR", unreleased),
            unittest.mock.patch.object(changelog, "RELEASES_DIR", releases),
        ):
            yield unreleased, releases


def write_fragment(unreleased: Path, name: str, data: object) -> Path:
    path = unreleased / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class FragmentValidationTests(unittest.TestCase):
    def test_change_fragment_returns_verbatim_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "20260924-chat.json"
            changelog.write_json(path, {"change": "Calls now show live transcription"})
            self.assertEqual(changelog.read_unreleased_fragment(path), ["Calls now show live transcription"])

    def test_change_whitespace_is_preserved_verbatim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "20260924-padded.json"
            changelog.write_json(path, {"change": "  padded  entry  "})
            self.assertEqual(changelog.read_unreleased_fragment(path), ["  padded  entry  "])

    def test_none_kind_contributes_no_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "20260924-internal.json"
            changelog.write_json(path, {"kind": "none"})
            self.assertEqual(changelog.read_unreleased_fragment(path), [])

    def test_invalid_fragments_fail(self) -> None:
        cases = (
            {},
            {"change": ""},
            {"change": "   "},
            {"change": 5},
            {"changes": ["a list is not the mobile fragment shape"]},
            ["not an object"],
            {"kind": "other"},
        )
        for index, data in enumerate(cases):
            with self.subTest(data=data), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / f"bad-{index}.json"
                changelog.write_json(path, data)
                with self.assertRaises(changelog.ChangelogError):
                    changelog.read_unreleased_fragment(path)


class CollectTests(unittest.TestCase):
    def test_collect_writes_release_and_consumes_fragments(self) -> None:
        with patched_changelog_dirs() as (unreleased, releases):
            write_fragment(unreleased, "20260924-a-search.json", {"change": "Search across all your memories"})
            write_fragment(unreleased, "20260925-b-tasks.json", {"change": "Export or delete multiple tasks at once"})
            release = changelog.collect("1.2.3", "2026-09-24")
            self.assertEqual(
                release,
                {
                    "version": "1.2.3",
                    "date": "2026-09-24",
                    "changes": ["Search across all your memories", "Export or delete multiple tasks at once"],
                },
            )
            self.assertEqual(changelog.read_json(releases / "1.2.3.json"), release)
            self.assertEqual(list(unreleased.glob("*.json")), [])

    def test_collect_merges_after_existing_lines_in_order(self) -> None:
        with patched_changelog_dirs() as (unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {"version": "1.2.3", "date": "2026-09-20", "changes": ["  kept verbatim  "]},
            )
            write_fragment(unreleased, "20260924-new.json", {"change": "New authored line"})
            release = changelog.collect("1.2.3", "2026-09-24")
            self.assertEqual(release["changes"], ["  kept verbatim  ", "New authored line"])
            self.assertEqual(release["date"], "2026-09-20")
            self.assertEqual(list(unreleased.glob("*.json")), [])

    def test_collect_with_existing_release_and_no_fragments_is_idempotent(self) -> None:
        with patched_changelog_dirs() as (unreleased, releases):
            release_path = releases / "1.2.3.json"
            changelog.write_json(
                release_path, {"version": "1.2.3", "date": "2026-09-20", "changes": ["Existing line"]}
            )
            before = release_path.read_text(encoding="utf-8")
            release = changelog.collect("1.2.3", "2026-09-24")
            self.assertEqual(release["changes"], ["Existing line"])
            self.assertEqual(release_path.read_text(encoding="utf-8"), before)

    def test_collect_fails_closed_without_fragments_or_release(self) -> None:
        with patched_changelog_dirs() as (unreleased, releases):
            with self.assertRaises(changelog.ChangelogError):
                changelog.collect("1.2.3", "2026-09-24")
            self.assertFalse((releases / "1.2.3.json").exists())

    def test_collect_none_only_fragments_persist_empty_changes(self) -> None:
        with patched_changelog_dirs() as (unreleased, releases):
            write_fragment(unreleased, "20260924-internal.json", {"kind": "none"})
            release = changelog.collect("1.2.3", "2026-09-24")
            self.assertEqual(release["changes"], [])
            self.assertEqual(list(unreleased.glob("*.json")), [])

    def test_collect_validates_every_fragment_before_mutating(self) -> None:
        with patched_changelog_dirs() as (unreleased, releases):
            write_fragment(unreleased, "20260924-good.json", {"change": "Good line"})
            write_fragment(unreleased, "20260925-bad.json", {"change": ""})
            with self.assertRaises(changelog.ChangelogError):
                changelog.collect("1.2.3", "2026-09-24")
            self.assertFalse((releases / "1.2.3.json").exists())
            self.assertTrue((unreleased / "20260924-good.json").is_file())
            self.assertTrue((unreleased / "20260925-bad.json").is_file())

    def test_collect_rejects_non_strict_version_and_date(self) -> None:
        with patched_changelog_dirs() as (unreleased, _releases):
            write_fragment(unreleased, "20260924-a.json", {"change": "A line"})
            for bad in ("v1.2.3", "1.2", "1.2.3.4", "1.02.3"):
                with self.subTest(version=bad):
                    with self.assertRaises(changelog.ChangelogError):
                        changelog.collect(bad, "2026-09-24")
            with self.assertRaises(changelog.ChangelogError):
                changelog.collect("1.2.3", "2026-13-45")
            with self.assertRaises(changelog.ChangelogError):
                changelog.collect("1.2.3", "24-09-2026")


class SinceLiveNotesTests(unittest.TestCase):
    """Store notes list only fragments merged to main after the live version's notes were set.

    Never repeat an item the live version already showed; when nothing new reached main, or history
    can't tell, the release has no changes and the store notes are the generic fallback.
    """

    @contextlib.contextmanager
    def dated_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unreleased = root / "app/changelog/unreleased"
            releases = root / "app/changelog/releases"
            unreleased.mkdir(parents=True)
            releases.mkdir(parents=True)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

            def git(*args, when=None):
                stamp = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when} if when else {}
                return subprocess.run(
                    ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.hooksPath=/dev/null",
                     "-c", "commit.gpgsign=false", *args],
                    cwd=root, env={**env, **stamp}, check=True, capture_output=True, text=True,
                ).stdout.strip()

            def add(name, data, when):
                unreleased.mkdir(parents=True, exist_ok=True)  # git drops it on checking out an older commit
                write_fragment(unreleased, name, data)
                git("add", "-A")
                git("commit", "-q", "-m", name, when=when)

            git("init", "-q", "-b", "main")
            (root / "README").write_text("x")
            git("add", "-A")
            git("commit", "-q", "-m", "root", when="2026-11-30T00:00:00Z")
            with (
                unittest.mock.patch.object(changelog, "ROOT", root),
                unittest.mock.patch.object(changelog, "UNRELEASED_DIR", unreleased),
                unittest.mock.patch.object(changelog, "RELEASES_DIR", releases),
            ):
                yield git, add, unreleased

    def test_only_fragments_merged_after_the_live_notes_are_collected(self) -> None:
        live_notes_set = datetime(2026, 12, 9, 8, 30, tzinfo=timezone.utc)
        with self.dated_repo() as (git, add, unreleased):
            add("20261201-old.json", {"change": "Already in the live version"}, "2026-12-01T10:00:00Z")
            add("20261210-new.json", {"change": "Calls now show live transcription"}, "2026-12-10T10:00:00Z")
            add("20261211-internal.json", {"kind": "none"}, "2026-12-11T10:00:00Z")
            # A branch commit dated before the boundary, merged after it: it counts from the merge.
            git("checkout", "-q", "-b", "feature", "HEAD~3")
            add("20261202-merged-late.json", {"change": "Search across all your memories"}, "2026-12-02T10:00:00Z")
            git("checkout", "-q", "main")
            git("merge", "-q", "--no-ff", "-m", "merge feature", "feature", when="2026-12-11T12:00:00Z")

            release = changelog.release_since("1.0.608", "2026-12-12", live_notes_set, source_commit=git("rev-parse", "HEAD"))
            changelog.write_json(changelog.RELEASES_DIR / "1.0.608.json", release)

            # Filename order, as collect always used.
            self.assertEqual(release["changes"], ["Search across all your memories", "Calls now show live transcription"])
            self.assertEqual(len(list(unreleased.glob("*.json"))), 4)
            notes = changelog.store_notes("1.0.608", "ios")
            self.assertNotIn("Already in the live version", notes)
            self.assertEqual(notes, "- Search across all your memories\n- Calls now show live transcription")

    def test_nothing_new_since_the_live_notes_gives_the_generic_text(self) -> None:
        with self.dated_repo() as (git, add, unreleased):
            add("20261201-old.json", {"change": "Already in the live version"}, "2026-12-01T10:00:00Z")
            add("20261210-internal.json", {"kind": "none"}, "2026-12-10T10:00:00Z")
            release = changelog.release_since("1.0.608", "2026-12-12", datetime(2026, 12, 9, tzinfo=timezone.utc), source_commit=git("rev-parse", "HEAD"))
            changelog.write_json(changelog.RELEASES_DIR / "1.0.608.json", release)
            self.assertEqual(release["changes"], [])
            self.assertEqual(changelog.store_notes("1.0.608", "ios"), changelog.EMPTY_RELEASE_NOTES)
            self.assertEqual(changelog.store_notes("1.0.608", "android"), "Bug fixes and improvements")
            self.assertTrue((unreleased / "20261201-old.json").exists())

    def test_history_that_does_not_reach_the_boundary_repeats_nothing(self) -> None:
        # A shallow checkout (or a boundary before the first commit) would make every fragment look new.
        with self.dated_repo() as (git, add, _unreleased):
            add("20261201-old.json", {"change": "Already in the live version"}, "2026-12-01T10:00:00Z")
            before_history = datetime(2026, 11, 1, tzinfo=timezone.utc)
            self.assertEqual(changelog.fragments_added_after(before_history), set())
            release = changelog.release_since("1.0.608", "2026-12-12", before_history, source_commit=git("rev-parse", "HEAD"))
            self.assertEqual(release["changes"], [])

    def test_boundary_in_the_future_selects_nothing(self) -> None:
        self.assertEqual(changelog.fragments_added_after(datetime.max.replace(tzinfo=timezone.utc)), set())

    def test_naive_boundary_is_refused(self) -> None:
        with self.assertRaises(changelog.ChangelogError):
            changelog.fragments_added_after(datetime(2026, 12, 9))

    def test_store_train_snapshots_are_independent_in_both_orders(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "mobile_daily_train", Path(__file__).resolve().parents[2] / "app/scripts/mobile_daily_train.py"
        )
        train = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = train
        spec.loader.exec_module(train)
        for order in (("ios", "android"), ("android", "ios")):
            with self.subTest(order=order), self.dated_repo() as (git, add, unreleased):
                add("early.json", {"change": "Early improvement"}, "2026-12-10T10:00:00Z")
                add("late.json", {"change": "Later improvement"}, "2026-12-11T10:00:00Z")
                git("tag", "v1.0.608+1700-ios-cm")
                git("tag", "v1.0.608+1700-android-cm")
                manual = changelog.RELEASES_DIR / "1.0.608.json"
                changelog.write_json(manual, {"version": "1.0.608", "date": "2026-12-01",
                                              "changes": ["Manual release must not leak"]})
                before = {path: path.read_bytes() for path in [manual, *unreleased.glob("*.json")]}
                boundaries = {"ios": datetime(2026, 12, 9, tzinfo=timezone.utc),
                              "android": datetime(2026, 12, 11, tzinfo=timezone.utc)}
                paths = {}
                with unittest.mock.patch.object(train, "spec_from_file_location", return_value=unittest.mock.Mock(loader=unittest.mock.Mock())), unittest.mock.patch.object(train, "module_from_spec", return_value=changelog):
                    for store in order:
                        paths[store] = train.ensure_release_notes(
                            "1.0.608", "2026-12-12", write=True, store=store, build="1700",
                            since=lambda store=store: boundaries[store],
                        )
                    self.assertNotEqual(paths["ios"], paths["android"])
                    # The real submission helper must render its supplied path,
                    # not silently read releases/<version>.json again.
                    self.assertEqual(train.promote.require_notes(paths["ios"], "1.0.608", "ios"),
                                     "- Early improvement\n- Later improvement")
                    self.assertEqual(train.promote.require_notes(paths["android"], "1.0.608", "android"),
                                     "Later improvement")
                    unknown = train.ensure_release_notes("1.0.608", "2026-12-12", write=True,
                                                         store=order[1], since=lambda: None, build="1700")
                    self.assertEqual(train.promote.require_notes(unknown, "1.0.608", order[1]),
                                     changelog.EMPTY_RELEASE_NOTES)
                    unproven = train.ensure_release_notes("1.0.608", "2026-12-12", write=True,
                                                          store=order[1], since=lambda: boundaries[order[1]], build="1701")
                    self.assertEqual(train.promote.require_notes(unproven, "1.0.608", order[1]), changelog.EMPTY_RELEASE_NOTES)
                    self.assertIsNone(train._release_notes_source(unproven))
                self.assertEqual({path: path.read_bytes() for path in before}, before)
                self.assertEqual(train._release_notes_source(paths[order[0]]),
                                 datetime(2026, 12, 11, 10, tzinfo=timezone.utc))

    def test_other_platform_only_delta_gets_generic_notes(self) -> None:
        with self.dated_repo() as (git, add, _):
            add("ios.json", {"change": "A new widget", "platforms": ["ios"]}, "2026-12-10T10:00:00Z")
            git("tag", "v1.0.608+1700-android-cm")
            source = changelog.source_commit_for_build("1.0.608", "1700", "android")
            release = changelog.release_since("1.0.608", "2026-12-12", datetime(2026, 12, 9, tzinfo=timezone.utc), source_commit=source)
            path = changelog.RELEASES_DIR / "android.json"
            changelog.write_json(path, release)
            self.assertEqual(changelog.store_notes("1.0.608", "android", release_path=path), changelog.EMPTY_RELEASE_NOTES)

    def test_candidate_snapshot_excludes_later_commits_and_later_fragment_edits(self) -> None:
        with self.dated_repo() as (git, add, unreleased):
            add("included.json", {"change": "In the candidate"}, "2026-12-10T10:00:00Z")
            git("tag", "v1.0.608+1700-ios-cm")
            add("later.json", {"change": "Not in the binary"}, "2026-12-11T10:00:00Z")
            add("included.json", {"change": "Edited after the binary"}, "2026-12-11T11:00:00Z")
            source = changelog.source_commit_for_build("1.0.608", "1700", "ios")
            release = changelog.release_since("1.0.608", "2026-12-12", datetime(2026, 12, 9, tzinfo=timezone.utc), source_commit=source)
            self.assertEqual(release["changes"], ["In the candidate"])
            self.assertEqual(datetime.fromisoformat(release["notes_source_time"]), datetime(2026, 12, 10, 10, tzinfo=timezone.utc))
            self.assertEqual(json.loads((unreleased / "included.json").read_text())["change"], "Edited after the binary")

    def test_missing_conflicting_and_non_main_build_tags_are_not_source_proof(self) -> None:
        with self.dated_repo() as (git, add, _):
            add("first.json", {"change": "First"}, "2026-12-10T10:00:00Z")
            self.assertIsNone(changelog.source_commit_for_build("1.0.608", "1700", "ios"))
            release = changelog.release_since("1.0.608", "2026-12-12", datetime(2026, 12, 9, tzinfo=timezone.utc))
            self.assertEqual(release["changes"], [])
            self.assertNotIn("notes_source_time", release)
            git("tag", "v1.0.608+1700-ios-cm")
            add("second.json", {"change": "Second"}, "2026-12-11T10:00:00Z")
            git("tag", "v1.0.608+1700-mobile-cm")
            self.assertIsNone(changelog.source_commit_for_build("1.0.608", "1700", "ios"))
            git("checkout", "-q", "-b", "branch")
            add("branch.json", {"change": "Not on main"}, "2026-12-11T11:00:00Z")
            git("tag", "v1.0.609+1701-ios-cm")
            git("checkout", "-q", "main")
            self.assertIsNone(changelog.source_commit_for_build("1.0.609", "1701", "ios"))

    def test_actual_writer_history_bootstrap_recovers_a_depth_one_checkout(self) -> None:
        repo = Path(__file__).resolve().parents[2]
        workflow = (repo / ".github/workflows/mobile_daily_train.yml").read_text().split("  run-direct:", 1)[1]
        checkout = workflow.split("- uses: actions/checkout@", 1)[1].split("- name:", 1)[0]
        self.assertIn("fetch-depth: 0", checkout)
        codemagic = (repo / "codemagic.yaml").read_text().split("  mobile-daily-train:", 1)[1].split("  mobile-rollout-advance:", 1)[0]
        bootstrap = "bash ../.github/scripts/prepare-mobile-changelog-history.sh"
        self.assertLess(codemagic.index(bootstrap), codemagic.index("--platform both"))
        with self.dated_repo() as (_, add, _), tempfile.TemporaryDirectory() as tmp:
            add("old.json", {"change": "Already live"}, "2026-12-01T10:00:00Z")
            add("new.json", {"change": "New change"}, "2026-12-10T10:00:00Z")
            clone = Path(tmp) / "clone"
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            subprocess.run(["git", "clone", "-q", "--depth=1", changelog.ROOT.as_uri(), str(clone)],
                           check=True, env=env, capture_output=True)
            subprocess.run(["git", "config", "core.hooksPath", "/dev/null"], cwd=clone, env=env, check=True)
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=clone, env=env)
            with unittest.mock.patch.object(changelog, "ROOT", clone), unittest.mock.patch.object(
                changelog, "UNRELEASED_DIR", clone / "app/changelog/unreleased"
            ):
                boundary = datetime(2026, 12, 9, tzinfo=timezone.utc)
                self.assertEqual(changelog.fragments_added_after(boundary), set())
                # Run the very script invoked by Codemagic, not a mocked fetch.
                script = repo / ".github/scripts/prepare-mobile-changelog-history.sh"
                subprocess.run(["bash", str(script)], cwd=clone / "app", env=env, check=True, capture_output=True)
                self.assertEqual(changelog.fragments_added_after(boundary), {"new.json"})
                self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=clone, env=env), head)
                # Full history is a no-op even when the remote is unavailable.
                subprocess.run(["git", "remote", "set-url", "origin", str(Path(tmp) / "missing")], cwd=clone, env=env, check=True)
                subprocess.run(["bash", str(script)], cwd=clone / "app", env=env, check=True, capture_output=True)

    def test_history_bootstrap_failure_stops_the_writer(self) -> None:
        script = Path(__file__).with_name("prepare-mobile-changelog-history.sh").resolve()
        with self.dated_repo() as (_, add, _), tempfile.TemporaryDirectory() as tmp:
            add("new.json", {"change": "New change"}, "2026-12-10T10:00:00Z")
            clone = Path(tmp) / "clone"
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            subprocess.run(["git", "clone", "-q", "--depth=1", changelog.ROOT.as_uri(), str(clone)], check=True, env=env, capture_output=True)
            subprocess.run(["git", "remote", "set-url", "origin", str(Path(tmp) / "missing")], cwd=clone, env=env, check=True)
            result = subprocess.run(["bash", str(script)], cwd=clone, env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)


class StoreNotesTests(unittest.TestCase):
    def test_missing_release_file_fails_closed(self) -> None:
        with patched_changelog_dirs():
            with self.assertRaises(changelog.ChangelogError):
                changelog.store_notes("9.9.9", "ios")

    def test_none_only_release_yields_exact_fallback(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(releases / "1.2.3.json", {"version": "1.2.3", "date": "2026-09-24", "changes": []})
            self.assertEqual(changelog.store_notes("1.2.3", "ios"), "Bug fixes and improvements")
            self.assertEqual(changelog.store_notes("1.2.3", "android"), "Bug fixes and improvements")

    def test_ios_notes_are_newline_bullets_within_budget(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {"version": "1.2.3", "date": "2026-09-24", "changes": ["First", "Second"]},
            )
            self.assertEqual(changelog.store_notes("1.2.3", "ios"), "- First\n- Second")

    def test_ios_notes_drop_trailing_whole_lines(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changes = ["x" * 3997, "dropped one", "dropped two"]
            changelog.write_json(
                releases / "1.2.3.json", {"version": "1.2.3", "date": "2026-09-24", "changes": changes}
            )
            notes = changelog.store_notes("1.2.3", "ios")
            self.assertEqual(notes, "- " + "x" * 3997)
            self.assertLessEqual(len(notes), changelog.IOS_NOTES_LIMIT)

    def test_ios_notes_reject_oversized_first_line(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {"version": "1.2.3", "date": "2026-09-24", "changes": ["x" * 4000]},
            )
            with self.assertRaises(changelog.ChangelogError):
                changelog.store_notes("1.2.3", "ios")

    def test_android_notes_join_authored_lines_within_budget(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {"version": "1.2.3", "date": "2026-09-24", "changes": ["First", "Second", "Third"]},
            )
            self.assertEqual(changelog.store_notes("1.2.3", "android"), "First; Second; Third")

    def test_android_notes_drop_trailing_lines_over_budget(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changes = ["a" * 498, "will not fit"]
            changelog.write_json(
                releases / "1.2.3.json", {"version": "1.2.3", "date": "2026-09-24", "changes": changes}
            )
            self.assertEqual(changelog.store_notes("1.2.3", "android"), "a" * 498)

    def test_android_notes_truncate_first_line_at_whole_word(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            first = "word " * 120 + "tailword"
            changelog.write_json(
                releases / "1.2.3.json", {"version": "1.2.3", "date": "2026-09-24", "changes": [first]}
            )
            notes = changelog.store_notes("1.2.3", "android")
            self.assertLessEqual(len(notes), changelog.ANDROID_NOTES_LIMIT)
            self.assertTrue(first.startswith(notes))
            self.assertEqual(first[len(notes)], " ")

    def test_android_notes_reject_first_line_without_whole_word(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {"version": "1.2.3", "date": "2026-09-24", "changes": ["x" * 600]},
            )
            with self.assertRaises(changelog.ChangelogError):
                changelog.store_notes("1.2.3", "android")

    def test_store_notes_never_rewrite_the_release_file(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            release_path = releases / "1.2.3.json"
            changelog.write_json(
                release_path,
                {"version": "1.2.3", "date": "2026-09-24", "changes": ["word " * 120 + "tailword"]},
            )
            before = release_path.read_text(encoding="utf-8")
            changelog.store_notes("1.2.3", "android")
            self.assertEqual(release_path.read_text(encoding="utf-8"), before)

    def test_store_notes_rejects_bad_platform_and_version(self) -> None:
        with patched_changelog_dirs():
            with self.assertRaises(changelog.ChangelogError):
                changelog.store_notes("1.2.3", "web")
            with self.assertRaises(changelog.ChangelogError):
                changelog.store_notes("v1.2.3", "ios")


class PlatformTagTests(unittest.TestCase):
    def test_platform_restricted_entry_ships_only_to_its_stores(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {
                    "version": "1.2.3",
                    "date": "2026-09-24",
                    "changes": [
                        "Shared improvement",
                        {"change": "Diagnostics now show Android disconnect reasons", "platforms": ["android"]},
                        {"change": "Recordings appear on the Lock Screen", "platforms": ["ios"]},
                    ],
                },
            )
            ios = changelog.store_notes("1.2.3", "ios")
            android = changelog.store_notes("1.2.3", "android")
            self.assertIn("Shared improvement", ios)
            self.assertIn("Lock Screen", ios)
            self.assertNotIn("Android", ios)
            self.assertIn("Shared improvement", android)
            self.assertIn("Android disconnect reasons", android)
            self.assertNotIn("Lock Screen", android)

    def test_platform_tag_survives_recollection(self) -> None:
        with patched_changelog_dirs() as (unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {
                    "version": "1.2.3",
                    "date": "2026-09-20",
                    "changes": [{"change": "iOS-only line", "platforms": ["ios"]}],
                },
            )
            write_fragment(unreleased, "20260924-new.json", {"change": "Later line"})
            release = changelog.collect("1.2.3", "2026-09-24")
            self.assertEqual(
                release["changes"],
                [{"change": "iOS-only line", "platforms": ["ios"]}, "Later line"],
            )

    def test_platform_fragment_restricts_its_line(self) -> None:
        with patched_changelog_dirs() as (unreleased, _releases):
            write_fragment(
                unreleased,
                "20260924-android.json",
                {"change": "Android-only line", "platforms": ["android"]},
            )
            self.assertEqual(
                changelog.read_unreleased_fragment(unreleased / "20260924-android.json"),
                [{"change": "Android-only line", "platforms": ["android"]}],
            )

    def test_platform_fragment_validation(self) -> None:
        cases = (
            {"change": "text", "platforms": []},
            {"change": "text", "platforms": ["web"]},
            {"change": "text", "platforms": "ios"},
            {"change": "text", "platforms": [5]},
            {"change": "text", "platforms": ["ios"], "extra": 1},
            {"platforms": ["ios"]},
            {"change": 5, "platforms": ["ios"]},
        )
        for index, data in enumerate(cases):
            with self.subTest(data=data), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / f"bad-{index}.json"
                changelog.write_json(path, data)
                with self.assertRaises(changelog.ChangelogError):
                    changelog.read_unreleased_fragment(path)

    def test_cross_platform_mention_in_ios_notes_fails(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {"version": "1.2.3", "date": "2026-09-24", "changes": ["Omi no longer crashes on Android"]},
            )
            with self.assertRaises(changelog.ChangelogError):
                changelog.store_notes("1.2.3", "ios")

    def test_cross_platform_mention_in_android_notes_fails(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {
                    "version": "1.2.3",
                    "date": "2026-09-24",
                    "changes": ["See your recording in the Dynamic Island on iOS 18"],
                },
            )
            with self.assertRaises(changelog.ChangelogError):
                changelog.store_notes("1.2.3", "android")

    def test_cross_platform_guard_is_whole_word(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {
                    "version": "1.2.3",
                    "date": "2026-09-24",
                    "changes": ["Curious behavior no longer fills your library"],
                },
            )
            self.assertIn("Curious", changelog.store_notes("1.2.3", "ios"))

    def test_tagged_entries_avoid_the_cross_platform_rejection(self) -> None:
        with patched_changelog_dirs() as (_unreleased, releases):
            changelog.write_json(
                releases / "1.2.3.json",
                {
                    "version": "1.2.3",
                    "date": "2026-09-24",
                    "changes": [
                        "Shared line",
                        {"change": "Omi no longer crashes on Android", "platforms": ["android"]},
                        {"change": "Recording controls arrive on the Lock Screen and Dynamic Island", "platforms": ["ios"]},
                    ],
                },
            )
            ios = changelog.store_notes("1.2.3", "ios")
            android = changelog.store_notes("1.2.3", "android")
            self.assertNotIn("Android", ios)
            self.assertNotIn("Dynamic Island", android)
            self.assertIn("Dynamic Island", ios)
            self.assertIn("crashes on Android", android)


class GatePathClassificationTests(unittest.TestCase):
    def test_internal_allowlist_paths_do_not_require_a_fragment(self) -> None:
        for path in sorted(checker.EXEMPT_APP_PATHS):
            with self.subTest(path=path):
                self.assertTrue(path.startswith("app/"))
                self.assertFalse(checker.is_app_change_requiring_changelog(path))

    def test_changelog_tree_is_exempt(self) -> None:
        for path in (
            "app/changelog/README.md",
            "app/changelog/unreleased/20260924-anything.json",
            "app/changelog/releases/1.2.3.json",
        ):
            with self.subTest(path=path):
                self.assertFalse(checker.is_app_change_requiring_changelog(path))

    def test_production_and_nonallowlisted_app_paths_require_a_fragment(self) -> None:
        for path in (
            "app/lib/main.dart",
            "app/test/widgets/chat_scroll_layout_test.dart",
            "app/scripts/l10n.py",
            "app/scripts/mobile_distribution.py",
        ):
            with self.subTest(path=path):
                self.assertTrue(checker.is_app_change_requiring_changelog(path))

    def test_non_app_paths_never_require_a_fragment(self) -> None:
        for path in (
            ".github/scripts/mobile-changelog.py",
            "backend/main.py",
            "desktop/macos/Desktop/Sources/AppDelegate.swift",
        ):
            with self.subTest(path=path):
                self.assertFalse(checker.is_app_change_requiring_changelog(path))


GIT = shutil.which("git")


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.email=mobile-changelog-test@example.invalid", "-c", "user.name=mobile-changelog-test", *args],
        text=True,
        cwd=repo,
    ).strip()


def commit_all(repo: Path, files: dict[str, str]) -> str:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fixture")
    return git(repo, "rev-parse", "HEAD")


@unittest.skipUnless(GIT, "git binary required for the diff gate fixtures")
class GateFixtureTests(unittest.TestCase):
    def run_gate(self, files: dict[str, str]) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q")
            base = commit_all(repo, {"README.md": "fixture repo\n"})
            head = commit_all(repo, files)
            with unittest.mock.patch.object(checker, "REPO_ROOT", repo):
                return checker.check_changelog(base, head)

    def test_spine_revision_needs_no_fragment_but_mixed_app_change_does(self) -> None:
        spine = {"app/test/spine/c1_capture_test.dart": "void main() {}\n"}
        code, _ = self.run_gate(spine)
        self.assertEqual(code, 0)

        code, message = self.run_gate({**spine, "app/lib/main.dart": "void main() {}\n"})
        self.assertEqual(code, 1)
        self.assertIn("app/lib/main.dart", message)
        self.assertNotIn("app/test/spine/c1_capture_test.dart", message)

    def test_app_change_without_fragment_fails(self) -> None:
        code, message = self.run_gate({"app/lib/main.dart": "void main() {}\n"})
        self.assertEqual(code, 1)
        self.assertIn("app/lib/main.dart", message)

    def test_app_change_with_none_fragment_passes(self) -> None:
        code, _ = self.run_gate(
            {
                "app/lib/main.dart": "void main() {}\n",
                "app/changelog/unreleased/20260924-internal.json": '{"kind": "none"}\n',
            }
        )
        self.assertEqual(code, 0)

    def test_app_change_with_user_facing_fragment_passes(self) -> None:
        code, _ = self.run_gate(
            {
                "app/lib/main.dart": "void main() {}\n",
                "app/changelog/unreleased/20260924-calls.json": '{"change": "Calls now show live transcription"}\n',
            }
        )
        self.assertEqual(code, 0)

    def test_all_allowlisted_internal_paths_pass_without_fragment(self) -> None:
        files = {path: "fixture\n" for path in checker.EXEMPT_APP_PATHS}
        code, _ = self.run_gate(files)
        self.assertEqual(code, 0)

    def test_nonallowlisted_app_path_still_requires_a_fragment(self) -> None:
        allowlisted = {path: "fixture\n" for path in checker.EXEMPT_APP_PATHS}
        code, message = self.run_gate({**allowlisted, "app/scripts/l10n.py": "fixture\n"})
        self.assertEqual(code, 1)
        self.assertIn("app/scripts/l10n.py", message)

    def test_new_fragment_identical_to_deleted_one_is_not_a_rename(self) -> None:
        # Integration sync 15: deleting a released `kind: none` fragment while adding a new
        # byte-identical one paired as R100 and the gate reported "no fragment".
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q")
            # Force rename detection so the fixture fails without --no-renames on any host config.
            git(repo, "config", "diff.renames", "true")
            base = commit_all(
                repo,
                {
                    "app/lib/main.dart": "void main() {}\n",
                    "app/changelog/unreleased/20260901-old.json": '{"kind": "none"}\n',
                },
            )
            git(repo, "rm", "-q", "app/changelog/unreleased/20260901-old.json")
            head = commit_all(
                repo,
                {
                    "app/lib/main.dart": "void main() { run(); }\n",
                    "app/changelog/unreleased/20261021-new.json": '{"kind": "none"}\n',
                },
            )
            with unittest.mock.patch.object(checker, "REPO_ROOT", repo):
                self.assertEqual(
                    checker.added_unreleased_fragment_paths(base, head),
                    ["app/changelog/unreleased/20261021-new.json"],
                )
                self.assertEqual(checker.check_changelog(base, head)[0], 0)

    def test_renamed_app_source_still_requires_a_fragment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q")
            git(repo, "config", "diff.renames", "true")
            base = commit_all(repo, {"app/lib/old_name.dart": "void main() {}\n"})
            git(repo, "mv", "app/lib/old_name.dart", "app/lib/new_name.dart")
            head = commit_all(repo, {})
            with unittest.mock.patch.object(checker, "REPO_ROOT", repo):
                code, message = checker.check_changelog(base, head)
            self.assertEqual(code, 1)
            self.assertIn("app/lib/new_name.dart", message)

    def test_invalid_fragment_fails_even_when_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q")
            base = commit_all(repo, {"README.md": "fixture repo\n"})
            head = commit_all(
                repo,
                {
                    "app/lib/main.dart": "void main() {}\n",
                    "app/changelog/unreleased/20260924-bad.json": "{}\n",
                },
            )
            with unittest.mock.patch.object(checker, "REPO_ROOT", repo):
                with self.assertRaises(SystemExit):
                    checker.check_changelog(base, head)

    def test_main_push_without_metadata_matches_pr_verdict(self) -> None:
        files = {
            "app/lib/main.dart": "void main() {}\n",
            "app/changelog/unreleased/20260924-calls.json": '{"change": "Calls now show live transcription"}\n',
        }
        first = self.run_gate(files)
        second = self.run_gate(files)
        self.assertEqual(first, second)
        self.assertEqual(first[0], 0)

        failing = {
            "app/lib/main.dart": "void main() {}\n",
        }
        first = self.run_gate(failing)
        second = self.run_gate(failing)
        self.assertEqual(first, second)
        self.assertEqual(first[0], 1)


if __name__ == "__main__":
    unittest.main()
