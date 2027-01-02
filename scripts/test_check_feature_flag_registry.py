#!/usr/bin/env python3
from __future__ import annotations

import json
import importlib.util
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from io import StringIO
from unittest import mock
from pathlib import Path

from git_test_env import clean_git_env

from check_feature_flag_registry import (
    BASELINE_PATH,
    MAX_UNRAMPED_PER_OWNER,
    RULINGS_PATH,
    check,
    check_fast,
    check_expiry,
    check_settlements,
    check_record_route,
    check_go_batch_cap,
    normalize_owner,
    owner_backlog,
    owner_tokens,
)
from feature_flag_registry import (
    admission_errors,
    ADMISSION_BASELINE_PATH,
    DEFAULT_OFF_HELP,
    effective_due,
    load_registry,
    ramp_due,
    experiment_expiry,
    render_shadow_expiry,
    shadow_expiry,
    validate_registry,
)
from render_feature_flag_registry import render, _deploy_index, _parse_mapping
from report_feature_flag_deadlines import TITLE, render_deadlines, sync_issue


def flag(key: str = "EXAMPLE_ENABLED", **overrides: object) -> dict[str, object]:
    lifecycle = overrides.get("lifecycle", "rollout")
    decision = overrides.get("decision", "pending")
    terminal = overrides.get(
        "terminal",
        (
            "keep"
            if lifecycle in {"ops_kill", "config_switch"}
            else {"graduate": "on", "ship": "on", "kill": "off", "keep": "keep"}.get(decision, "on")
        ),
    )
    entry: dict[str, object] = {
        "key": key,
        "aliases": [],
        "kind": "env",
        "lifecycle": "rollout",
        "surfaces": ["backend"],
        "summary": "Fixture gate",
        "fail": "open" if lifecycle == "ops_kill" else "closed",
        "owner": "tester",
        "created": "2026-08-01",
        "review_by": "2026-11-15",
        "decision": "pending",
        "terminal": terminal,
    }
    if lifecycle == "rollout":
        entry["auto_action"] = "revert"
    entry.update(overrides)
    return entry


def ramp_plan(**overrides: object) -> dict[str, object]:
    ramp: dict[str, object] = {
        "cohorts": ["release-probe", "1%", "5% 3h", "25%", "100%"],
        "clean_metric": "checkout_error_rate",
        "expander": "release-owner session",
        "done_by": "2026-11-20",
    }
    ramp.update(overrides)
    return ramp


def extension(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "until": "2026-11-15",
        "reason": "Complete the staged cohort readout",
        "by": "release-owner lane",
        "granted": "2026-11-01",
    }
    fields.update(overrides)
    return fields


class GoBatchCap(unittest.TestCase):
    def test_one_in_one_out(self):
        keys = {f"GO_BATCH_{i}" for i in range(12)} | {"OTHER"}
        errors = []
        check_go_batch_cap(keys, errors)
        self.assertEqual(errors, [])
        check_go_batch_cap(keys | {"GO_BATCH_NEW"}, errors)
        self.assertIn("13/12", errors[0])


class RegistryFixture(unittest.TestCase):
    def setUp(self) -> None:
        git_env = mock.patch.dict(os.environ, clean_git_env(), clear=True)
        git_env.start()
        self.addCleanup(git_env.stop)
        self.temp = tempfile.TemporaryDirectory(prefix="omi-flag-registry-")
        self.root = Path(self.temp.name)
        subprocess.run(
            ["git", "init", "-q"],
            cwd=self.root,
            check=True,
            env=clean_git_env(),
        )
        self.write("backend/service.py", "import os\nENABLED_NAME = 'EXAMPLE_ENABLED'\nos.getenv(ENABLED_NAME)\n")
        self.write("config/feature-flags.yaml", self.yaml([flag()]))

    def test_default_as_of_uses_utc_even_when_local_date_is_ahead(self) -> None:
        self.write_flags([flag(review_by="2026-11-01")])
        # At UTC midnight minus one hour, a UTC+7 host already says Nov 9.
        instant = datetime(2026, 11, 8, 23, tzinfo=timezone.utc)
        with mock.patch("check_feature_flag_registry.datetime") as clock:
            clock.now.return_value = instant
            errors, warnings = check(self.root, check_render=False)
        clock.now.assert_called_once_with(timezone.utc)
        self.assertEqual([], errors)
        self.assertIn("within the 7-day grace", "\n".join(warnings))
        self.assertTrue(check(self.root, check_render=False, as_of=date(2026, 11, 9))[0])

    def test_live_policy_guard_preserves_default_on_kills_and_accepts_opt_in_lifecycles(self) -> None:
        path = Path(__file__).resolve().parents[1] / "backend/config/policy/guard.py"
        spec = importlib.util.spec_from_file_location("flag_registry_policy_guard", path)
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        cohort = flag("BATCH_LIVE_STT_RETIRE_PERCENT", notes="Nested batch cohort")
        for default_on in (True, False):
            self.write("backend/config/policy/kill_switches.py", f"KILL_SWITCHES = {{'EXAMPLE_ENABLED': {default_on!r}}}\n")
            for lifecycle in ("ops_kill", "config_switch", "rollout", "experiment"):
                with self.subTest(default_on=default_on, lifecycle=lifecycle):
                    self.write("config/feature-flags.yaml", self.yaml([flag(lifecycle=lifecycle), cohort]))
                    expected = lifecycle == "ops_kill" or (not default_on and lifecycle in {"config_switch", "rollout"})
                    self.assertEqual(expected, not guard.registry_violations(self.root))
            self.write("config/feature-flags.yaml", self.yaml([cohort]))
            self.assertIn("EXAMPLE_ENABLED", "\n".join(guard.registry_violations(self.root)))

    def test_shared_boolean_parser_fail_field_is_enforced(self) -> None:
        with mock.patch("check_feature_flag_registry.parser_defaults", return_value={"EXAMPLE_ENABLED": "open"}):
            errors, _ = check(self.root, check_render=False, as_of=date(2026, 10, 1))
        self.assertTrue(any("EXAMPLE_ENABLED: fail must be open" in error for error in errors))

    def test_kill_switch_reader_must_obey_every_off_word(self) -> None:
        cases = {
            "os.getenv('EXAMPLE_ENABLED', 'true').strip().lower() != 'false'": True,
            "os.environ.get(NAME, 'on') == 'off'": True,
            "os.getenv('EXAMPLE_ENABLED', 'true').lower() not in {'0', 'false', 'off'}": True,
            "os.getenv('EXAMPLE_ENABLED', 'true').lower() not in {'0', 'false', 'off', 'no'}": False,
            "default_on('EXAMPLE_ENABLED')": False,
        }
        for lifecycle in ("ops_kill", "config_switch"):
            row = flag(lifecycle=lifecycle, fail="open", decision="keep")
            del row["review_by"]
            self.write("config/feature-flags.yaml", self.yaml([row]))
            for read, partial in cases.items():
                with self.subTest(lifecycle=lifecycle, read=read):
                    self.write("backend/utils/example.py", f"NAME = 'EXAMPLE_ENABLED'\ndef enabled():\n    return {read}\n")
                    errors, _ = check(self.root, check_render=False, as_of=date(2026, 10, 1))
                    flagged = any("EXAMPLE_ENABLED ignores some off words" in error for error in errors)
                    self.assertEqual(partial and lifecycle == "ops_kill", flagged, errors)

    def test_renderer_checks_and_generates_parser_fail_field(self) -> None:
        self.write(
            "backend/config/refactor_modes.py",
            "def default_on(name, *, environ=None): return True\n"
            "def default_off(name, *, environ=None): return False\n",
        )
        self.write(
            "backend/config/example.py",
            "from config.refactor_switches import default_on\ndef enabled(): return default_on('EXAMPLE_ENABLED', False)\n",
        )
        renderer = Path(__file__).with_name("render_feature_flag_registry.py")
        import sys

        command = [sys.executable, str(renderer), "--root", str(self.root), "--as-of", "2026-10-01"]
        checked = subprocess.run(command + ["--check-parsers"], capture_output=True, text=True)
        self.assertEqual(checked.returncode, 1, checked.stdout + checked.stderr)
        self.assertIn("EXAMPLE_ENABLED", checked.stderr)
        rendered = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(rendered.returncode, 0, rendered.stdout + rendered.stderr)
        checked = subprocess.run(command + ["--check-parsers"], capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertEqual(load_registry(self.root / "config/feature-flags.yaml")["flags"][0]["fail"], "open")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, relative: str, content: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    @staticmethod
    def yaml(
        flags: list[dict[str, object]],
        ignore: list[dict[str, str]] | None = None,
        retired: list[dict[str, object]] | None = None,
    ) -> str:
        return "\n".join(
            [
                "flags:",
                *(f"  - {json.dumps(entry)}" for entry in flags),
                "ignore:",
                *(f"  - {json.dumps(entry)}" for entry in (ignore or [])),
                "retired:",
                *(f"  - {json.dumps(entry)}" for entry in (retired or [])),
                "",
            ]
        )

    def errors(self) -> list[str]:
        return check(self.root, check_render=False, as_of=date(2026, 11, 8))[0]

    def write_flags(self, rows: list[dict[str, object]]) -> None:
        self.write("config/feature-flags.yaml", self.yaml(rows))
        self.write("backend/service.py", "import os\n" + "".join(f"os.getenv({row['key']!r})\n" for row in rows))

    def commit_fixture(self) -> str:
        identity = [
            "-c",
            "user.email=flags@example.test",
            "-c",
            "user.name=Flag Tests",
            "-c",
            "core.hooksPath=/dev/null",
        ]
        for args in (["add", "-A"], ["commit", "-qm", "fixture"]):
            subprocess.run(["git", *identity, *args], cwd=self.root, check=True, env=clean_git_env())
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()

    def backlog_base(self, count: int = MAX_UNRAMPED_PER_OWNER, **overrides: object) -> list[dict[str, object]]:
        rows = [flag(f"EXAMPLE_{index}_ENABLED", **overrides) for index in range(count)]
        self.write_flags(rows)
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        return rows

    def overdue_base(self, *, decided: bool = False) -> dict[str, object]:
        row = flag(
            review_by="2026-11-01",
            aliases=["OLD_ENABLED"],
            **({"decision": "kill"} if decided else {"ramp": ramp_plan(done_by="2026-11-01")}),
        )
        self.write("config/feature-flags.yaml", self.yaml([row]))
        self.write("backend/service.py", "import os\nos.getenv('EXAMPLE_ENABLED')\nos.getenv('OLD_ENABLED')\n")
        self.write(
            BASELINE_PATH,
            json.dumps(
                [
                    {
                        "key": "EXAMPLE_ENABLED",
                        "owner": "tester",
                        "class": "decided-read" if decided else "deadline",
                        "due": "2026-11-01",
                        "required_action": "retire the code path" if decided else "ramp or retire",
                    }
                ]
            ),
        )
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        return row

    def delta_errors(self, day: str = "2026-11-30") -> str:
        errors, _ = check(self.root, check_render=False, as_of=date.fromisoformat(day))
        return "\n".join(errors)

    def test_untouched_debt_is_reported_and_ops_kill_additions_pass(self) -> None:
        original = self.overdue_base()
        new = [
            flag(key, lifecycle="ops_kill", decision="keep")
            for key in (
                "CONVERSATIONS_V3_SITDOWN_AT_DEFAULT",
                "CONVERSATIONS_V3_ABSORB_LATE_SPEECH",
            )
        ]
        for row in new:
            del row["review_by"]
        self.write("config/feature-flags.yaml", self.yaml([original, *new]))
        with (self.root / "backend/service.py").open("a", encoding="utf-8") as service:
            for row in new:
                service.write(f"os.getenv({row['key']!r})\n")
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual("", self.delta_errors())
        self.assertIn("FLAG_BASELINE_DEBT n=1 past_due=1", output.getvalue())
        body, needs_tracking = render_deadlines(output.getvalue(), "https://example.org/registry")
        self.assertTrue(needs_tracking)
        self.assertEqual(1, body.count("EXAMPLE_ENABLED"))
        self.assertIn("baseline debt", body)
        self.assertIn("review due 2026-11-01", body)
        self.assertIn("ramp due 2026-11-01", body)
        self.assertIn("Required action: ramp, retire, or add one extension", body)
        bad = dict(new[0], lifecycle="unknown")
        self.write("config/feature-flags.yaml", self.yaml([original, bad, new[1]]))
        self.assertIn("lifecycle", self.delta_errors())

    def test_code_only_diff_enforces_added_alias_reader_and_unregistered_read(self) -> None:
        self.overdue_base(decided=True)
        source = (self.root / "backend/service.py").read_text(encoding="utf-8")
        self.write("backend/service.py", "# unrelated comment\n" + source)
        self.assertEqual("", self.delta_errors())
        self.write("backend/service.py", source + "os.getenv('NEW_UNREGISTERED_ENABLED')\n")
        self.assertIn("unregistered feature flag: NEW_UNREGISTERED_ENABLED", self.delta_errors())
        self.write("backend/service.py", source + "os.getenv('OLD_ENABLED')\n")
        self.assertIn("EXAMPLE_ENABLED decided kill but code still reads it", self.delta_errors())

    def test_swift_environment_reader_blocks_only_when_added(self) -> None:
        self.overdue_base(decided=True)
        path = "desktop/macos/Desktop/Sources/Surface.swift"
        source = (
            'let enabled = ProcessInfo.processInfo.environment["EXAMPLE_ENABLED"] == "true"\n'
            'let temp = ProcessInfo.processInfo.environment["TMPDIR"]\n'
        )
        self.write(path, source)
        self.assertEqual(
            "EXAMPLE_ENABLED decided kill but code still reads it (due 2026-11-01): retire the code path",
            self.delta_errors(),
        )
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.write(path, "// unrelated comment\n" + source)
        self.assertEqual("", self.delta_errors())

    def test_existing_python_reader_is_not_added_when_the_file_gains_a_scan_token(self) -> None:
        # python_reads skips a file with no getenv/_HEADER/... token. When an edit adds such a
        # token, the file's untouched flag read must still align with the base, not count as added.
        self.overdue_base()
        path = "backend/routers/surface.py"
        source = "def gate(policy):\n    return policy.enabled('EXAMPLE_ENABLED')\n"
        self.write(path, source)
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.write(path, "REGION_HEADER = 'X-Omi-Region'\n\n\n" + source)
        self.assertEqual("", self.delta_errors())
        self.write(path, "REGION_HEADER = 'X-Omi-Region'\n\n\n" + source + "\n\ndef again(policy):\n    return policy.enabled('EXAMPLE_ENABLED')\n")
        self.assertIn("overdue beyond the 7-day grace: EXAMPLE_ENABLED", self.delta_errors())

    def test_added_reader_can_resolve_from_an_edited_constant(self) -> None:
        self.overdue_base(decided=True)
        self.write("backend/consumer.py", "import os\nNAME = 'OLD_ENABLED'\nos.getenv(NAME)\n")
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.write("backend/consumer.py", "import os\nNAME = 'EXAMPLE_ENABLED'\nos.getenv(NAME)\n")
        self.assertIn("EXAMPLE_ENABLED decided kill but code still reads it", self.delta_errors())

    def test_shorter_notes_do_not_reopen_an_overdue_row(self) -> None:
        row = dict(self.overdue_base(), notes="Read once. The arm had an invented result.")
        self.write("config/feature-flags.yaml", self.yaml([row]))
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.write("config/feature-flags.yaml", self.yaml([dict(row, notes="Read once.")]))
        self.assertEqual("", self.delta_errors())
        for edit in ({"notes": row["notes"] + " More."}, {"notes": "Read once.", "summary": "Changed ramp behavior"}):
            with self.subTest(edit):
                self.write("config/feature-flags.yaml", self.yaml([dict(row, **edit)]))
                self.assertIn("overdue beyond the 7-day grace: EXAMPLE_ENABLED", self.delta_errors())

    def test_touched_baseline_row_requires_a_current_ruling_for_its_key(self) -> None:
        row = self.overdue_base()
        other = flag("OTHER_ENABLED", review_by="2026-11-01")
        self.write("config/feature-flags.yaml", self.yaml([dict(row, summary="Changed ramp behavior"), other]))
        source = (self.root / "backend/service.py").read_text(encoding="utf-8")
        self.write("backend/service.py", source + "os.getenv('OTHER_ENABLED')\n")
        self.assertIn("review overdue beyond the 7-day grace: EXAMPLE_ENABLED", self.delta_errors())

        self.write(
            RULINGS_PATH,
            json.dumps(
                [
                    {
                        "keys": ["EXAMPLE_ENABLED"],
                        "decision_ref": "Fixture ruling",
                        "done_by": "2026-12-12",
                    }
                ]
            ),
        )
        active = self.delta_errors("2026-12-12")
        self.assertIn("review overdue beyond the 7-day grace: OTHER_ENABLED", active)
        self.assertNotIn("review overdue beyond the 7-day grace: EXAMPLE_ENABLED", active)
        self.assertNotIn("retire EXAMPLE_ENABLED", active)
        self.write("config/feature-flags.yaml", self.yaml([dict(row, summary="Changed ramp behavior")]))
        self.write("backend/service.py", source)
        # While the ruling is current (on/before done_by), editing the row passes; once past done_by,
        # the expiry ratchet fires even during the 7-day grace window.
        self.assertEqual("", self.delta_errors("2026-12-12"))
        grace_errors = self.delta_errors("2026-12-19")
        self.assertIn("retire EXAMPLE_ENABLED", grace_errors)
        self.assertNotIn("overdue beyond", grace_errors)
        errors = self.delta_errors("2026-12-20")
        self.assertIn("review overdue beyond the 7-day grace: EXAMPLE_ENABLED", errors)
        self.assertIn("ramp overdue beyond the 7-day grace: EXAMPLE_ENABLED", errors)

    def test_baseline_rejects_growth_and_only_allows_removing_resolved_keys(self) -> None:
        self.overdue_base()
        records = json.loads((self.root / BASELINE_PATH).read_text(encoding="utf-8"))
        self.write(BASELINE_PATH, json.dumps([*records, dict(records[0], key="GROWTH_ENABLED")]))
        self.assertIn("baseline growth is forbidden (GROWTH_ENABLED)", self.delta_errors())
        self.write(BASELINE_PATH, "[]")
        self.assertIn("cannot remove still-broken key EXAMPLE_ENABLED", self.delta_errors())
        self.write(
            RULINGS_PATH,
            json.dumps(
                [
                    {
                        "keys": ["EXAMPLE_ENABLED"],
                        "decision_ref": "Fixture ruling",
                        "done_by": "2027-01-01",
                    }
                ]
            ),
        )
        self.assertIn("cannot remove still-broken key EXAMPLE_ENABLED", self.delta_errors())
        self.write(RULINGS_PATH, "[]")
        self.write(
            "config/feature-flags.yaml",
            self.yaml([], ignore=[{"key": key, "reason": "fixture"} for key in ("EXAMPLE_ENABLED", "OLD_ENABLED")]),
        )
        self.assertIn("cannot remove still-broken key EXAMPLE_ENABLED", self.delta_errors())
        self.write_flags([])
        self.assertEqual("", self.delta_errors())

    def test_baseline_rows_for_retired_or_absent_keys_are_rejected_as_stale(self) -> None:
        self.overdue_base()
        retired = {
            "key": "EXAMPLE_ENABLED",
            "kind": "env",
            "retired": "2026-11-20",
            "reason": "Superseded",
        }
        self.write("config/feature-flags.yaml", self.yaml([], retired=[retired]))
        self.write("backend/service.py", "import os\n")
        self.assertIn(f"{BASELINE_PATH}: stale row for retired key EXAMPLE_ENABLED; delete it", self.delta_errors())
        self.write("config/feature-flags.yaml", self.yaml([]))
        self.assertIn(
            f"{BASELINE_PATH}: stale row for EXAMPLE_ENABLED, which is absent from config/feature-flags.yaml; delete it",
            self.delta_errors(),
        )
        self.write(BASELINE_PATH, "[]")
        self.assertNotIn("stale row", self.delta_errors())

    def test_retained_baseline_key_cannot_move_its_live_reader_to_ignore(self) -> None:
        self.overdue_base()
        for reader in ("EXAMPLE_ENABLED", "OLD_ENABLED"):
            with self.subTest(reader=reader):
                self.write("backend/service.py", f"import os\nos.getenv({reader!r})\n")
                self.write("config/feature-flags.yaml", self.yaml([], ignore=[{"key": reader, "reason": "fixture"}]))
                output = StringIO()
                with redirect_stdout(output):
                    errors = self.delta_errors()
                self.assertIn("cannot remove the registry row for still-read baseline key EXAMPLE_ENABLED", errors)
                self.assertIn("review overdue beyond the 7-day grace: EXAMPLE_ENABLED", errors)
                body, needs_tracking = render_deadlines(output.getvalue(), "https://example.org/registry")
                self.assertTrue(needs_tracking)
                self.assertIn("` EXAMPLE_ENABLED ` (baseline debt)", body)
                self.assertIn("review due 2026-11-01", body)
                self.assertIn("ramp due 2026-11-01", body)

    def test_newly_overdue_main_row_is_reported_without_growing_the_baseline(self) -> None:
        self.backlog_base(count=1, review_by="2026-11-01")
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual("", self.delta_errors())
        body, needs_tracking = render_deadlines(output.getvalue(), "https://example.org/registry")
        self.assertTrue(needs_tracking)
        self.assertIn("EXAMPLE_0_ENABLED", body)
        self.assertNotIn("baseline debt", body)

    def test_owner_at_cap_cannot_add_rollout_but_under_cap_can(self) -> None:
        rows = self.backlog_base()
        self.write_flags(rows + [flag("NEW_ENABLED", decision="ship")])
        self.commit_fixture()
        self.assertIn("NEW_ENABLED: owner=tester had 2 unramped flags", "\n".join(self.errors()))
        self.assertIn("ramp or retire before adding", "\n".join(self.errors()))
        # Existing merge-base debt still gates new rollout rows; additions in
        # this diff must also fit within the remaining debt allowance.
        rows[-1]["decision"] = "ship"
        self.write_flags(rows)
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.write_flags(rows + [flag("UNDER_CAP_ENABLED")])
        self.assertEqual([], self.errors())
        self.write_flags(rows + [flag("UNDER_CAP_ENABLED"), flag("ANOTHER_ENABLED")])
        self.assertIn("would have 3 unramped flags after this diff", "\n".join(self.errors()))

    def test_multiple_additions_cannot_bypass_owner_cap(self) -> None:
        self.backlog_base(count=0)
        rows = [flag(f"NEW_{index}_ENABLED") for index in range(3)]
        self.write_flags(rows[:2])
        self.assertEqual([], self.errors())
        self.write_flags(rows)
        self.assertIn("would have 3 unramped flags after this diff", "\n".join(self.errors()))

    def test_multiple_live_ramps_do_not_consume_owner_debt_cap(self) -> None:
        self.backlog_base(count=0)
        self.write_flags([flag(f"NEW_{index}_ENABLED", ramp=ramp_plan(done_by="2026-11-15")) for index in range(6)])
        self.assertEqual([], self.errors())

    def test_pre_existing_rows_count_without_blocking_retroactively(self) -> None:
        rows = self.backlog_base(MAX_UNRAMPED_PER_OWNER + 1)
        rows[0]["summary"] = "Edited pre-existing rollout"
        self.write_flags(rows)
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual([], self.errors())
        self.assertIn("FLAG_OWNER_BACKLOG owner=tester unramped=3", output.getvalue())

    def test_only_new_rollouts_for_the_capped_owner_are_blocked(self) -> None:
        rows = self.backlog_base()
        ops = flag("OPS_ENABLED", lifecycle="ops_kill", decision="keep")
        ops.pop("review_by")
        self.write_flags(rows + [ops, flag("OTHER_ENABLED", owner="other")])
        self.assertEqual([], self.errors())

    def test_backlog_exception_warns_through_expiry_then_errors(self) -> None:
        rows = self.backlog_base(review_by="2026-12-01")
        self.write_flags(rows + [flag("NEW_ENABLED", review_by="2026-12-01")])
        exceptions = {"tester": {"expires": "2026-11-20", "reason": "Approved migration overlap"}}
        with mock.patch("check_feature_flag_registry.OWNER_BACKLOG_EXCEPTIONS", exceptions):
            errors, warnings = check(self.root, check_render=False, as_of=date(2026, 11, 20))
            self.assertEqual([], errors)
            self.assertIn("owner backlog exception expires 2026-11-20", "\n".join(warnings))
            self.assertIn("Approved migration overlap", "\n".join(warnings))
            errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 21))
            self.assertIn("owner backlog exception expired 2026-11-20", "\n".join(errors))
            self.assertIn("ramp or retire before adding", "\n".join(errors))

    def test_backlog_exception_requires_expiry_and_reason(self) -> None:
        rows = self.backlog_base()
        self.write_flags(rows + [flag("NEW_ENABLED")])
        for exception in (
            {"reason": "missing expiry"},
            {"expires": "bad", "reason": "bad date"},
            {"expires": "2026-11-20", "reason": " "},
        ):
            with self.subTest(exception=exception), mock.patch(
                "check_feature_flag_registry.OWNER_BACKLOG_EXCEPTIONS", {"tester": exception}
            ):
                self.assertIn("requires an ISO expires date and nonempty reason", "\n".join(self.errors()))

    def test_missing_merge_base_warns_and_skips_gate(self) -> None:
        errors, warnings = check(self.root, check_render=False, as_of=date(2026, 10, 1))
        self.assertEqual([], errors)
        self.assertIn("WARNING: registry diff rules and owner backlog gate skipped", "\n".join(warnings))
        self.assertIn("merge-base with origin/main", "\n".join(warnings))

    def test_missing_registry_at_base_warns_and_skips_gate(self) -> None:
        (self.root / "config/feature-flags.yaml").unlink()
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.write_flags([flag()])
        errors, warnings = check(self.root, check_render=False, as_of=date(2026, 10, 1))
        self.assertEqual([], errors)
        self.assertIn("WARNING: registry diff rules and owner backlog gate skipped", "\n".join(warnings))

    def test_backlog_normalizes_owners_in_output_and_gate(self) -> None:
        rows = self.backlog_base(owner="  Tester (omi-lifecycle)  ")
        self.write_flags(rows + [flag("NEW_ENABLED", owner="TESTER")])
        output = StringIO()
        with redirect_stdout(output):
            errors = self.errors()
        self.assertIn("FLAG_OWNER_BACKLOG owner=tester unramped=3\n", output.getvalue())
        self.assertIn("NEW_ENABLED: owner=tester had 2 unramped flags", "\n".join(errors))

    def test_normalize_owner_collapses_whitespace_left_by_annotations(self) -> None:
        self.assertEqual("alice bob", normalize_owner("Alice (team) Bob"))
        self.assertEqual("alice bob", normalize_owner("  alice\tBOB "))

    def test_backlog_counts_only_pending_or_undecided_rollouts(self) -> None:
        # undecided is a legacy decision spelling, even if current schema rejects new uses.
        rows = [
            flag(),
            flag("LEGACY_ENABLED", owner="TESTER (lead)", decision="undecided"),
            flag("SHIPPED_ENABLED", decision="ship"),
            flag("EXPERIMENT_ENABLED", lifecycle="experiment"),
            flag("KILL_ENABLED", lifecycle="ops_kill", decision="keep"),
        ]
        self.assertEqual({"tester": 2}, owner_backlog({"flags": rows}))

    def test_gate_uses_merge_base_not_origin_main_tip(self) -> None:
        rows = self.backlog_base()
        base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()
        self.write_flags([dict(row, decision="ship") for row in rows])
        tip = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", tip], cwd=self.root, check=True)
        subprocess.run(["git", "checkout", "-q", "--detach", base], cwd=self.root, check=True)
        self.write_flags(rows + [flag("NEW_ENABLED")])
        self.commit_fixture()
        self.assertIn("ramp or retire before adding", "\n".join(self.errors()))

    def test_kill_after_readout_is_a_reviewed_nonterminal_experiment(self) -> None:
        self.write("backend/docs/experiment.md", "Pre-registered readout")
        row = flag(
            lifecycle="experiment",
            decision="kill_after_readout",
            terminal="undecided",
            review_by="2026-10-30",
            prereg="backend/docs/experiment.md",
        )
        self.assertEqual(validate_registry({"flags": [row], "ignore": [], "retired": []}, root=self.root), [])
        for changes in ({"terminal": "off"}, {"lifecycle": "rollout"}):
            errors = validate_registry({"flags": [{**row, **changes}], "ignore": [], "retired": []}, root=self.root)
            self.assertTrue(any("kill_after_readout requires" in error for error in errors))

    def test_finds_literal_and_module_constant_env_reads_with_locations(self) -> None:
        self.write(
            "backend/service.py",
            "import os\nNAME = 'MISSING_MODE'\nos.getenv(NAME)\nos.environ.get('OTHER_ENABLED')\nos.environ['THIRD_STOP']\n",
        )
        errors = "\n".join(self.errors())
        self.assertIn("backend/service.py:3: unregistered feature flag: MISSING_MODE", errors)
        self.assertIn("backend/service.py:4: unregistered feature flag: OTHER_ENABLED", errors)
        self.assertIn("backend/service.py:5: unregistered feature flag: THIRD_STOP", errors)

    def test_central_kill_switch_reads_are_not_stale_and_still_require_registration(self) -> None:
        self.write("backend/service.py", "from config.policy import kill_switch\nkill_switch('EXAMPLE_ENABLED')\n")
        self.assertEqual([], self.errors())
        self.write(
            "backend/service.py",
            "from config.policy import kill_switch\nkill_switch('EXAMPLE_ENABLED')\nkill_switch('MISSING_ENABLED')\n",
        )
        self.assertIn("backend/service.py:3: unregistered feature flag: MISSING_ENABLED", self.errors())

    def test_swift_dart_and_build_define_patterns_require_registry_entries(self) -> None:
        self.write(
            "desktop/macos/Desktop/Sources/Feature.swift",
            'static let killSwitchFlagName = "missing_macos_kill"\nisFeatureEnabled("missing_enable")\n',
        )
        self.write(
            "app/lib/services/experiments/registry.dart",
            "ExperimentDefinition<String>(\n  key: 'missing-mobile-experiment',\n)\n",
        )
        self.write("desktop/windows/src/renderer/flags.ts", "import.meta.env.VITE_ENABLE_MISSING_WINDOWS\n")
        self.write("web/admin/src/flags.ts", "process.env.NEXT_PUBLIC_ENABLE_MISSING_WEB\n")
        self.write(
            "web/app/src/lib/gate.ts", "class Gate {\n  static readonly enabledFlag = 'missing-web-posthog';\n}\n"
        )
        errors = "\n".join(self.errors())
        for key in (
            "missing_macos_kill",
            "missing_enable",
            "missing-mobile-experiment",
            "VITE_ENABLE_MISSING_WINDOWS",
            "NEXT_PUBLIC_ENABLE_MISSING_WEB",
            "missing-web-posthog",
        ):
            self.assertIn(f"unregistered feature flag: {key}", errors)
        self.assertIn("desktop/macos/Desktop/Sources/Feature.swift:1", errors)
        self.assertIn("web/admin/src/flags.ts:1", errors)

    def test_dart_kill_switch_constant_is_cataloged(self) -> None:
        self.write(
            "app/lib/services/experiments/watch_copy_dedupe.dart",
            "class Policy { static const killSwitchFlag = 'watch_copy_dedupe_off'; }\n",
        )
        self.assertIn("unregistered feature flag: watch_copy_dedupe_off", "\n".join(self.errors()))
        kill = flag(
            "watch_copy_dedupe_off",
            kind="posthog",
            surfaces=["mobile"],
            lifecycle="ops_kill",
            decision="keep",
            terminal="keep",
            posthog={"row": "expected", "role": "kill"},
        )
        kill.pop("review_by")
        self.write("config/feature-flags.yaml", self.yaml([flag(), kill]))
        self.assertEqual([], self.errors())

    def test_swift_sdk_constant_read_is_a_real_surface_not_an_unconditional_declaration(self) -> None:
        key = "fixture-remote-stop"
        self.write(
            "config/feature-flags.yaml",
            self.yaml(
                [flag(), flag(key, kind="posthog", surfaces=["macos"], posthog={"row": "expected", "role": "kill"})]
            ),
        )
        source = 'enum Stop {\n static let key = "fixture-remote-stop"\n static var killed: Bool {\n PostHogSDK.shared.getFeatureFlag(key, sendFeatureFlagEvent: false) as? Bool == true\n }\n}\n'
        self.write("desktop/macos/Desktop/Sources/Stop.swift", source)
        self.assertEqual(self.errors(), [])
        self.write(
            "desktop/macos/Desktop/Sources/Stop.swift",
            source.replace(' PostHogSDK.shared.getFeatureFlag', ' // PostHogSDK.shared.getFeatureFlag'),
        )
        self.assertIn("stale registry entry: delete it or restore the read: " + key, self.errors())

    def test_go_flag_store_rule_is_a_read_only_when_the_code_evaluates_it(self) -> None:
        rule = flag("go_store_lane", kind="posthog", surfaces=["backend"], posthog={"row": "absent", "role": "enable"})
        self.write("config/feature-flags.yaml", self.yaml([flag(), rule]))
        source = 'package main\n\nconst laneFlag = "go_store_lane"\n\nvar on = syncreceipts.FlagEnabled(s, uid, laneFlag)\n'
        self.write("backend-go/cmd/workerd/lane.go", source)
        self.assertEqual([], self.errors())
        self.write("backend-go/cmd/workerd/lane.go", source.replace("FlagEnabled(s, uid, laneFlag)", "Other()"))
        self.assertIn("stale registry entry: delete it or restore the read: go_store_lane", self.errors())

    def test_cataloged_node_runtime_gate_is_not_stale(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml([flag(), flag("ADMIN_GATE_ENABLED", surfaces=["web-admin"])]))
        self.write("web/admin/lib/flags.ts", "process.env.ADMIN_GATE_ENABLED !== '1'\n")
        self.assertEqual(self.errors(), [])

    def test_commented_node_runtime_gate_stays_stale(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml([flag(), flag("ADMIN_GATE_ENABLED", surfaces=["web-admin"])]))
        self.write("web/admin/lib/flags.ts", "// process.env.ADMIN_GATE_ENABLED !== '1'\n")
        self.assertIn("stale registry entry: delete it or restore the read: ADMIN_GATE_ENABLED", self.errors())

    def test_hook_git_environment_does_not_redirect_fixture_git_reads(self) -> None:
        with mock.patch.dict(
            os.environ, {"GIT_DIR": "/nonexistent-outer-git-dir", "GIT_WORK_TREE": "/nonexistent-outer-worktree"}
        ):
            self.assertEqual(self.errors(), [])

    def test_commented_client_gate_names_are_not_code_reads(self) -> None:
        self.write("web/admin/src/commented.ts", "// process.env.NEXT_PUBLIC_ENABLE_OLD_WIDGET\n")
        self.write("desktop/macos/Desktop/Sources/Commented.swift", '// static let flagName = "old-macos-flag"\n')
        self.assertEqual(self.errors(), [])

    def test_alias_without_code_read_is_stale(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml([flag(aliases=["FORMER_ENABLED"])]))
        self.assertIn("stale registry entry: delete it or restore the read: FORMER_ENABLED", self.errors())

    def test_reads_tracked_at_head_are_scanned_in_sparse_checkout(self) -> None:
        # Cone-mode sparse checkouts do not materialise out-of-cone sources:
        # the read scanner must fall back to the HEAD blob or every app/web
        # flag is misreported as stale in a backend-scoped lane.
        self.write(
            "app/lib/services/experiments/gate.dart",
            "final a = ExperimentDefinition<String>(key: 'SPARSE_MOBILE_GATE');\n",
        )
        self.write(
            "config/feature-flags.yaml",
            self.yaml([flag(), flag(key="SPARSE_MOBILE_GATE", surfaces=["mobile"])]),
        )
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        identity = ["-c", "user.email=flags@example.test", "-c", "user.name=Flag Tests"]
        subprocess.run(["git", "-C", str(self.root), *identity, "add", "-A"], check=True, env=env)
        subprocess.run(["git", "-C", str(self.root), *identity, "commit", "-qm", "fixture"], check=True, env=env)
        (self.root / "app/lib/services/experiments/gate.dart").unlink()
        self.assertEqual(self.errors(), [])
        # An alias with no read on disk or at HEAD is still stale: the HEAD
        # fallback widens sparse visibility, it does not weaken the check.
        (self.root / "config/feature-flags.yaml").write_text(
            self.yaml([flag(), flag(key="SPARSE_MOBILE_GATE", surfaces=["mobile"], aliases=["SPARSE_GONE"])]),
            encoding="utf-8",
        )
        errors = self.errors()
        self.assertIn("stale registry entry: delete it or restore the read: SPARSE_GONE", errors)
        self.assertNotIn("stale registry entry: delete it or restore the read: SPARSE_MOBILE_GATE", errors)

    def test_deploy_key_missing_from_registry(self) -> None:
        self.write(
            "backend/deploy/runtime_env/_base.yaml",
            "environment_shared:\n  cloud_run:\n    services:\n      backend:\n        env:\n          MISSING_KILL_SWITCH:\n            value: false\n",
        )
        self.assertTrue(
            any(
                "backend/deploy/runtime_env/_base.yaml:6: undeclared registry flag: MISSING_KILL_SWITCH" in e
                for e in self.errors()
            )
        )

    def test_rejects_bad_enums_duplicate_alias_and_posthog_schema(self) -> None:
        entries = [flag(kind="mystery", aliases=["EXAMPLE_ENABLED"], lifecycle="experiment", review_by="nonsense")]
        self.write("config/feature-flags.yaml", self.yaml(entries))
        errors = "\n".join(validate_registry(load_registry(self.root / "config/feature-flags.yaml")))
        self.assertIn("invalid kind", errors)
        self.assertIn("duplicate key or alias", errors)
        self.assertIn("review_by must be an ISO date", errors)
        self.write("config/feature-flags.yaml", self.yaml([flag(kind="posthog")]))
        self.assertIn("posthog requires row expected|absent", "\n".join(self.errors()))

    def test_readout_role_is_only_for_experiments_with_a_row(self) -> None:
        readout = {"row": "expected", "role": "readout"}
        cases = [
            (flag(kind="posthog", posthog=readout), True),
            (flag(kind="posthog", posthog={"row": "absent", "role": "readout"}, lifecycle="experiment"), True),
            (flag(kind="posthog", posthog=readout, lifecycle="experiment", prereg="exp.md"), False),
        ]
        self.write("exp.md", "# prereg\n")
        for entry, refused in cases:
            errors = "\n".join(validate_registry({"flags": [entry]}, root=self.root))
            self.assertEqual("role readout requires lifecycle experiment and row expected" in errors, refused, entry)

    def test_ship_decision_is_accepted_and_rendered(self) -> None:
        self.write("backend/docs/experiments/EXP-fixture.md", "# Closure\n")
        self.write(
            "config/feature-flags.yaml",
            self.yaml(
                [
                    flag(
                        lifecycle="experiment",
                        decision="ship",
                        review_by="2026-11-01",
                        prereg="backend/docs/experiments/EXP-fixture.md",
                    )
                ]
            ),
        )
        self.assertEqual(self.errors(), [])
        registry = load_registry(self.root / "config/feature-flags.yaml")
        output = render(self.root, registry, date(2026, 10, 8))
        self.assertTrue(any("ship" in line for line in output.splitlines() if line.startswith("| `EXAMPLE_ENABLED` |")))

    def test_with_legacy_keeps_a_dated_rollout_until_deletion(self) -> None:
        entry = flag(decision="with_legacy", terminal="off", review_by="2026-12-15")
        self.assertEqual(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root), [])
        entry["terminal"] = "on"
        errors = "\n".join(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("decision with_legacy requires terminal off", errors)
        entry["terminal"] = "off"
        del entry["review_by"]
        errors = "\n".join(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("review_by", errors)

    def test_unknown_decision_is_rejected(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml([flag(decision="unknown")]))
        self.assertIn("invalid decision", "\n".join(self.errors()))

    def test_terminal_is_required_and_decisions_must_match_terminal(self) -> None:
        missing = flag()
        del missing["terminal"]
        errors = "\n".join(validate_registry({"flags": [missing], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("terminal is required", errors)
        wrong = flag(decision="graduate", terminal="off")
        errors = "\n".join(validate_registry({"flags": [wrong], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("decision graduate requires terminal on", errors)
        wrong_switch = flag(lifecycle="ops_kill", terminal="undecided")
        errors = "\n".join(validate_registry({"flags": [wrong_switch], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("ops_kill terminal must be keep", errors)

    def test_post_cutoff_pending_rollout_accepts_complete_ramp_and_render_shows_it(self) -> None:
        entry = flag(
            created="2026-10-21",
            review_by="2026-11-30",
            terminal="undecided",
            ramp=ramp_plan(),
        )
        self.write("config/feature-flags.yaml", self.yaml([entry]))
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 10, 21))
        self.assertEqual(errors, [])
        output = render(self.root, {"flags": [entry], "ignore": [], "retired": []}, date(2026, 10, 21))
        self.assertIn(
            "| `EXAMPLE_ENABLED` | release-probe → 1% → 5% 3h → 25% → 100% | "
            "checkout_error_rate | release-owner session | 2026-11-20 |",
            output,
        )

    def test_post_cutoff_pending_rollout_requires_ramp(self) -> None:
        entry = flag(created="2026-10-21", terminal="undecided")
        errors = "\n".join(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("ramp is required", errors)

    def _shadow_errors(self, entry: dict[str, object]) -> str:
        return "\n".join(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root))

    def test_new_mode_row_requires_shadow_block(self) -> None:
        entry = flag("NEW_PATH_MODE", created="2026-11-28", review_by="2026-12-10", ramp=ramp_plan(done_by="2026-12-10"))
        self.assertIn("shadow is required", self._shadow_errors(entry))
        older = flag("OLD_PATH_MODE", created="2026-11-27", review_by="2026-12-10", ramp=ramp_plan(done_by="2026-12-10"))
        self.assertNotIn("shadow is required", self._shadow_errors(older))
        killed = flag("DEAD_PATH_MODE", created="2026-11-28", review_by="2026-12-10", decision="kill")
        self.assertNotIn("shadow is required", self._shadow_errors(killed))
        direct = flag("NEW_THING_SHADOW_ENABLED", created="2026-11-28", review_by="2026-12-10", ramp=ramp_plan(done_by="2026-12-10"))
        self.assertNotIn("shadow is required", self._shadow_errors(direct))
        direct["shadow"] = {"readout_by": "2026-12-01", "metric": "omi_thing_total"}
        self.assertIn("only for config.refactor_modes", self._shadow_errors(direct))

    def test_keep_cannot_remove_shadow_or_partial_deadline(self):
        kept = flag("TEST_MODE", decision="keep", terminal="keep", created="2026-12-01", review_by="2026-12-15")
        self.assertIn("shadow is required", self._shadow_errors(kept))
        kept["shadow"] = {"readout_by": "2026-12-03", "metric": "test_total"}
        errors = []
        check_settlements({"flags": [kept]}, date(2026, 12, 8), errors)
        self.assertIn("promote or delete", errors[0])
        for lifecycle in ("rollout", "experiment"):
            old = flag("CUSTOM", lifecycle=lifecycle, partial=True, created="2026-12-01")
            new = dict(old, decision="keep", terminal="keep")
            del new["partial"]
            errors = []
            check_settlements({"flags": [new]}, date(2026, 12, 2), errors, base={"flags": [old]})
            self.assertIn("cannot drop partial", errors[0])

    def test_settlement_mirror_drift_fails_registry_check(self):
        self.write_flags([flag("TEST_PERCENT", created="2026-11-07", ramp=ramp_plan(done_by="2026-11-15"))])
        self.write("config/feature-flag-settlements.json", "{}")
        self.assertIn("settlement drift", "\n".join(self.errors()))

    def test_settlement_deadline_includes_day_seven_without_review_grace(self):
        for row in (
            flag("TEST_MODE", shadow={"readout_by": "2026-12-03", "metric": "test_total"}),
            flag("TEST_PERCENT"),
            flag("direct-shadow"),
            flag("CUSTOM", partial=True),
            flag("RAMP", ramp=ramp_plan(initial_percent=5)),
            flag("CHANNEL", intent="cohort_feature"),
        ):
            row.update(created="2026-12-01", review_by="2027-01-01", extension={"until": "2027-01-10"})
            for day, expected in ((7, False), (8, True), (9, True)):
                errors = []
                check_settlements({"flags": [row]}, date(2026, 12, day), errors)
                self.assertEqual(bool(errors), expected, row)
            for rows in ([], [dict(row, decision="graduate")], [dict(row, decision="kill")]):
                errors = []
                check_settlements({"flags": rows}, date(2026, 12, 9), errors)
                self.assertEqual(errors, [])

    def test_only_reasoned_bounded_ruling_extends_runtime_and_check(self):
        key = "TEST_MODE"
        row = flag(key, created="2026-12-01", shadow={"readout_by": "2026-12-03", "metric": "test_total"})
        registry = {"flags": [row]}
        with mock.patch.dict("feature_flag_registry.EXPIRY_RULINGS", {key: ("R-20261201-01", "Finish readout", date(2026, 12, 10))}):
            self.assertEqual(shadow_expiry(registry)[key], "2026-12-10")
            errors = []
            check_settlements(registry, date(2026, 12, 9), errors)
            self.assertEqual(errors, [])
        for reason, end in (("", 10), ("Finish readout", 23)):
            with mock.patch.dict("feature_flag_registry.EXPIRY_RULINGS", {key: ("R-20261201-01", reason, date(2026, 12, end))}):
                with self.assertRaises(ValueError):
                    shadow_expiry(registry)

    def test_settlement_refuses_reset_or_unmarked_partial(self):
        row = flag("CUSTOM", created="2026-12-01", partial=True)
        for change in ({"created": "2026-12-08"}, {"partial": False}):
            errors = []
            check_settlements({"flags": [{**row, **change}]}, date(2026, 12, 9), errors, base={"flags": [row]})
            self.assertTrue(errors)

    def test_shadow_block_bounds_readout_and_names_metric(self) -> None:
        base = dict(created="2026-11-28", review_by="2026-12-20", ramp=ramp_plan(done_by="2026-12-20"))
        ok = flag("NEW_PATH_MODE", shadow={"readout_by": "2026-12-05", "metric": "omi_new_path_agree_total"}, **base)
        self.assertEqual("", self._shadow_errors(ok))
        late = flag("NEW_PATH_MODE", shadow={"readout_by": "2026-12-06", "metric": "omi_new_path_agree_total"}, **base)
        self.assertIn("0 to 7 days after created", self._shadow_errors(late))
        unnamed = flag("NEW_PATH_MODE", shadow={"readout_by": "2026-12-01", "metric": "the agree rate"}, **base)
        self.assertIn("shadow.metric", self._shadow_errors(unnamed))
        extra = flag("NEW_PATH_MODE", shadow={"readout_by": "2026-12-01", "metric": "m", "forever": True}, **base)
        self.assertIn("exactly readout_by and metric", self._shadow_errors(extra))
        switch = flag("NEW_PATH_MODE", lifecycle="config_switch", shadow={"readout_by": "2026-12-01", "metric": "m"})
        switch.pop("review_by")
        self.assertIn("shadow requires rollout or experiment", self._shadow_errors(switch))

    def test_shadow_expiry_table_covers_aliases_and_drift_fails_check(self) -> None:
        entry = flag(
            "NEW_PATH_MODE",
            aliases=["NEW_PATH_LEGACY_MODE"],
            created="2026-11-28",
            review_by="2026-12-20",
            ramp=ramp_plan(done_by="2026-12-20"),
            shadow={"readout_by": "2026-12-01", "metric": "omi_new_path_agree_total"},
        )
        registry = {"flags": [entry], "ignore": [], "retired": []}
        self.assertEqual(
            {"NEW_PATH_LEGACY_MODE": "2026-12-05", "NEW_PATH_MODE": "2026-12-05"}, shadow_expiry(registry)
        )
        self.write_flags([entry])
        self.write("backend/service.py", "import os\nos.getenv('NEW_PATH_MODE')\nos.getenv('NEW_PATH_LEGACY_MODE')\n")
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 28))
        self.assertIn("shadow expiry table drift", "\n".join(errors))
        self.write("backend/config/shadow_expiry.py", render_shadow_expiry(load_registry(self.root / "config/feature-flags.yaml")))
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 28))
        self.assertNotIn("shadow expiry table drift", "\n".join(errors))

    def _experiment(self, **overrides: object) -> dict[str, object]:
        self.write("docs/test.md", "prereg")
        self.write("backend/config/reliability_experiments.py", "HOME_BET_FLAG_KEY = 'home_bet'\n")
        fields: dict[str, object] = dict(
            kind="posthog", lifecycle="experiment", created="2026-12-31", review_by="2027-01-13", terminal="undecided",
            intent="experiment", approval_ref="R-20261230-06", prereg="docs/test.md", metric="home_visible",
            min_effect=2.5, sample_per_arm=4000, guardrails=["audio_loss"], expires_at="2027-01-13",
            posthog={"row": "absent", "role": "enable"},
        )
        return flag(**{"key": "home_bet", **fields, **overrides})

    def test_new_reliability_experiment_names_its_test_and_end(self) -> None:
        self.assertEqual("", self._shadow_errors(self._experiment()))
        for field, bad in (
            ("intent", "cohort_feature"), ("approval_ref", ""), ("prereg", None), ("metric", " "),
            ("min_effect", 0), ("min_effect", True), ("min_effect", float("nan")), ("sample_per_arm", 10.5),
            ("sample_per_arm", None), ("guardrails", []), ("guardrails", "audio_loss"), ("guardrails", [""]),
            ("expires_at", None), ("expires_at", "2026-12-31"), ("expires_at", "2027-01-15"),
        ):
            with self.subTest(field=field, bad=bad):
                self.assertIn(f"a reliability experiment needs {field}", self._shadow_errors(self._experiment(**{field: bad})))

    def test_experiment_fields_bind_new_backend_only_reliability_rows(self) -> None:
        bare = dict(min_effect=None, sample_per_arm=None, guardrails=None, expires_at=None)
        for exempt in ({"created": "2026-12-30"}, {"surfaces": ["mobile"]}, {"surfaces": ["backend", "mobile"]},
                       {"decision": "ship", "terminal": "on"}, {"key": "other-reader-test"}):
            with self.subTest(exempt=exempt):
                row = self._experiment(**bare, **exempt)
                self.assertNotIn("a reliability experiment needs", self._shadow_errors(row))
                self.assertEqual({}, experiment_expiry({"flags": [dict(row, expires_at="2027-01-13")]}, self.root))

    def test_killing_an_experiment_keeps_its_end_date(self) -> None:
        for decision in ("pending", "kill"):
            row = self._experiment(decision=decision, terminal="off" if decision == "kill" else "undecided")
            self.assertEqual("", self._shadow_errors(row))
            self.assertEqual({"home_bet": "2027-01-13"}, experiment_expiry({"flags": [row]}, self.root))

    def test_experiment_end_date_drift_fails_check(self) -> None:
        self.write_flags([self._experiment()])
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 12, 31))
        self.assertIn("expiry table drift", "\n".join(errors))
        table = render_shadow_expiry(load_registry(self.root / "config/feature-flags.yaml"), self.root)
        self.assertIn("'home_bet': '2027-01-13'", table)
        self.write("backend/config/shadow_expiry.py", table)
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 12, 31))
        self.assertNotIn("expiry table drift", "\n".join(errors))

    def test_ramp_requires_all_fields(self) -> None:
        entry = flag(
            created="2026-10-21",
            review_by="2026-11-30",
            terminal="undecided",
            ramp=ramp_plan(expander=""),
        )
        errors = "\n".join(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("ramp.expander is required", errors)

    def test_ramp_done_by_cannot_exceed_review_by(self) -> None:
        entry = flag(
            created="2026-10-21",
            review_by="2026-11-19",
            terminal="undecided",
            ramp=ramp_plan(done_by="2026-11-20"),
        )
        errors = "\n".join(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("ramp.done_by must be on or before review_by", errors)

    def test_single_user_ramp_terminal_step_is_rejected(self) -> None:
        for final_step in ("David-only", "single user"):
            with self.subTest(final_step=final_step):
                entry = flag(
                    created="2026-10-21",
                    review_by="2026-11-30",
                    terminal="undecided",
                    ramp=ramp_plan(cohorts=["release-probe", final_step]),
                )
                errors = "\n".join(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root))
                self.assertIn("terminal step must not be single-user", errors)

    def test_pre_cutoff_pending_rollout_is_grandfathered_with_warning_count(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml([flag()]))
        errors, warnings = check(self.root, check_render=False, as_of=date(2026, 10, 20))
        self.assertEqual(errors, [])
        self.assertTrue(any("WARNING: 1 grandfathered pending/undecided rollout rows lack ramp" in w for w in warnings))

    def test_rollout_and_experiment_owners_cannot_be_unowned(self) -> None:
        entry = flag(owner="unowned")
        errors = "\n".join(validate_registry({"flags": [entry], "ignore": [], "retired": []}, root=self.root))
        self.assertIn("rollout owner must not be unowned", errors)

    def test_duplicates_across_flag_alias_ignore_and_retired_are_rejected(self) -> None:
        self.write(
            "config/feature-flags.yaml",
            self.yaml(
                [flag(aliases=["OLD_ENABLED"])],
                ignore=[{"key": "OLD_ENABLED", "reason": "Test"}],
                retired=[
                    {
                        "key": "EXAMPLE_ENABLED",
                        "kind": "posthog",
                        "retired": "2026-09-24",
                        "reason": "Test",
                        "posthog": {"row": "delete"},
                    }
                ],
            ),
        )
        errors = "\n".join(self.errors())
        self.assertIn("duplicate key or alias: OLD_ENABLED", errors)
        self.assertIn("duplicate key or alias: EXAMPLE_ENABLED", errors)

    def test_review_by_has_seven_day_grace_then_fails(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml([flag(review_by="2026-10-13")]))
        errors, warnings = check(self.root, check_render=False, as_of=date(2026, 10, 20))
        self.assertEqual(errors, [])
        self.assertTrue(any("within the 7-day grace: EXAMPLE_ENABLED (due 2026-10-13, owner tester)" in w for w in warnings))
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 10, 21))
        self.assertIn("review overdue beyond the 7-day grace: EXAMPLE_ENABLED", "\n".join(errors))

    def test_effective_due_uses_later_review_or_extension_date(self) -> None:
        self.assertEqual(date(2026, 11, 15), effective_due(flag()))
        self.assertEqual(date(2026, 11, 15), effective_due(flag(extension=extension(until="2026-11-05"))))
        self.assertEqual(date(2026, 11, 20), effective_due(flag(extension=extension(until="2026-11-20"))))
        self.assertEqual(
            date(2026, 11, 15), ramp_due(flag(ramp=ramp_plan(done_by="2026-11-01"), extension=extension()))
        )
        self.assertEqual(date(2026, 11, 20), ramp_due(flag(ramp=ramp_plan(), extension=extension())))

    def test_extension_defers_review_and_preserves_grace_boundary(self) -> None:
        self.write_flags([flag(review_by="2026-11-01", extension=extension())])
        errors, warnings = check(self.root, check_render=False, as_of=date(2026, 11, 22))
        self.assertEqual([], errors)
        self.assertIn("(due 2026-11-15, owner tester)", "\n".join(warnings))
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 23))
        self.assertIn(
            "review overdue beyond the 7-day grace: EXAMPLE_ENABLED (due 2026-11-15, owner tester): "
            "ramp, retire, or add one extension", errors
        )

    def test_ramp_deadline_uses_same_extension_and_grace(self) -> None:
        row = flag(review_by="2026-12-01", ramp=ramp_plan(done_by="2026-11-01"))
        self.write_flags([row])
        self.assertEqual([], check(self.root, check_render=False, as_of=date(2026, 11, 8))[0])
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 9))
        self.assertEqual([
            "ramp overdue beyond the 7-day grace: EXAMPLE_ENABLED (done_by 2026-11-01, owner tester): "
            "ramp, retire, or add one extension"
        ], errors)
        self.write_flags([dict(row, extension=extension())])
        self.assertEqual([], check(self.root, check_render=False, as_of=date(2026, 11, 22))[0])
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 23))
        self.assertIn("(done_by 2026-11-15, owner tester)", "\n".join(errors))

    def test_decided_rows_require_code_retirement_after_grace(self) -> None:
        self.write("docs/prereg.md", "# readout\n")
        for decision in ("graduate", "ship", "kill", "kill_after_readout"):
            with self.subTest(decision=decision):
                row = flag(decision=decision, review_by="2026-11-01")
                if decision == "kill_after_readout":
                    row.update(lifecycle="experiment", terminal="undecided", prereg="docs/prereg.md")
                self.write_flags([row])
                self.assertEqual([], check(self.root, check_render=False, as_of=date(2026, 11, 8))[0])
                errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 9))
                self.assertEqual([
                    f"EXAMPLE_ENABLED decided {decision} but code still reads it (due 2026-11-01): retire the code path"
                ], errors)

    def test_extension_schema_rejects_invalid_dates_reason_and_lane(self) -> None:
        cases = [
            (extension(until="2026-11-16"), "0 to 14 days"),
            (extension(until="2026-10-31"), "0 to 14 days"),
            (extension(until="bad"), "extension.until must be an ISO date"),
            (extension(granted=None), "extension.granted must be an ISO date"),
            (extension(reason=""), "extension.reason"),
            (extension(reason="ReNeW"), "extension.reason"),
            (extension(reason=" extend "), "extension.reason"),
            (extension(reason="TBD"), "extension.reason"),
            (extension(reason="Later"), "extension.reason"),
            (extension(reason="Needs more"), "extension.reason"),
            (extension(by=" "), "extension.by"),
            ({"until": "2026-11-15"}, "extension.granted"),
            (None, "extension must be an object"),
        ]
        for value, message in cases:
            with self.subTest(value=value):
                errors = validate_registry({"flags": [flag(extension=value)], "ignore": [], "retired": []}, root=self.root)
                self.assertIn(message, "\n".join(errors))
        self.assertEqual([], validate_registry({"flags": [flag(extension=extension())], "ignore": [], "retired": []}, root=self.root))

    def test_second_extension_or_removal_is_refused_against_base(self) -> None:
        rows = self.backlog_base(count=1, extension=extension())
        for changes in ({"extension": extension(until="2026-11-16", granted="2026-11-02")}, {}):
            row = dict(rows[0])
            row.pop("extension")
            row.update(changes)
            self.write_flags([row])
            self.assertIn(f"{row['key']}: second extension refused: ramp or retire", self.errors())
        self.write_flags(rows)
        self.assertEqual([], self.errors())

    def test_graduating_an_extended_row_may_drop_its_extension(self) -> None:
        rows = self.backlog_base(count=1, extension=extension())
        row = {
            key: value for key, value in rows[0].items() if key not in {"extension", "ramp", "review_by"}
        }
        row.update(lifecycle="config_switch", decision="keep", terminal="keep")
        self.write_flags([row])
        self.assertNotIn(f"{row['key']}: second extension refused: ramp or retire", self.errors())

    def test_original_dates_cannot_be_moved_later_even_with_extension(self) -> None:
        rows = self.backlog_base(count=1, ramp=ramp_plan(done_by="2026-11-01"))
        key = rows[0]["key"]
        for changes in (
            {"review_by": "2026-11-16"},
            {"ramp": ramp_plan(done_by="2026-11-02")},
            {"review_by": "2026-11-16", "extension": extension()},
        ):
            with self.subTest(changes=changes):
                self.write_flags([dict(rows[0], **changes)])
                self.assertIn(f"{key}: due date moved later without an extension; add extension: instead", self.errors())
        self.write_flags([dict(rows[0], extension=extension())])
        self.assertEqual([], self.errors())

    def test_new_rows_are_exempt_from_date_movement_rule(self) -> None:
        rows = self.backlog_base(count=1)
        self.write_flags(rows + [flag("NEW_ENABLED", review_by="2026-12-01", ramp=ramp_plan())])
        self.assertEqual([], self.errors())

    def test_decision_change_cannot_hide_later_original_dates(self) -> None:
        rows = self.backlog_base(count=1, ramp=ramp_plan(done_by="2026-11-01"))
        for decision, terminal in (("ship", "on"), ("kill", "off")):
            for changes in ({"review_by": "2026-12-01"}, {"ramp": ramp_plan(done_by="2026-11-02")}):
                with self.subTest(decision=decision, changes=changes):
                    self.write_flags([dict(rows[0], decision=decision, terminal=terminal, **changes)])
                    self.assertIn("due date moved later without an extension", "\n".join(self.errors()))

    def test_extension_grant_cannot_be_future_dated(self) -> None:
        registry = {
            "flags": [flag(extension=extension(granted="2099-01-01", until="2099-01-15"))],
            "ignore": [],
            "retired": [],
        }
        errors = validate_registry(registry, root=self.root, as_of=date(2026, 11, 8))
        self.assertIn("EXAMPLE_ENABLED: extension.granted must not be in the future", errors)
        self.assertEqual([], validate_registry(registry, root=self.root, as_of=date(2099, 1, 1)))

    def test_already_decided_rows_cannot_postpone_original_dates(self) -> None:
        for decision in ("ship", "graduate", "kill"):
            rows = self.backlog_base(count=1, decision=decision, ramp=ramp_plan(done_by="2026-11-01"))
            for changes in ({"review_by": "2026-12-01"}, {"ramp": ramp_plan(done_by="2026-11-02")}):
                with self.subTest(decision=decision, changes=changes):
                    self.write_flags([dict(rows[0], **changes)])
                    self.assertIn("due date moved later without an extension", "\n".join(self.errors()))

    def test_existing_ramp_cannot_be_removed_while_its_deadline_applies(self) -> None:
        rows = self.backlog_base(count=1, review_by="2026-12-01", ramp=ramp_plan(done_by="2026-11-01"))
        row = dict(rows[0])
        row.pop("ramp")
        self.write_flags([row])
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 9))
        self.assertIn(f"{row['key']}: ramp deadline removed; keep the plan, ramp, or retire", errors)
        # The approved permanent-lifecycle relabel removes an inapplicable plan.
        row.update(lifecycle="config_switch", decision="keep", terminal="keep")
        row.pop("review_by")
        self.write_flags([row])
        self.assertEqual([], self.errors())

    def test_missing_base_warns_and_skips_all_diff_rules(self) -> None:
        self.backlog_base(count=1)
        self.write_flags([flag(extension=extension())])
        with mock.patch("check_feature_flag_registry.load_base_registry", side_effect=ValueError("base unavailable")):
            errors, warnings = check(self.root, check_render=False, as_of=date(2026, 11, 1))
        self.assertEqual([], errors)
        self.assertIn("registry diff rules and owner backlog gate skipped", "\n".join(warnings))
        self.assertIn("base unavailable", "\n".join(warnings))

    def test_missing_base_warns_and_skips_new_owner_classification(self) -> None:
        self.backlog_base(count=1)
        self.write_flags([flag(owner="dazheng / auditfix")])
        with mock.patch("check_feature_flag_registry.load_base_registry", side_effect=ValueError("base unavailable")):
            errors, warnings = check(self.root, check_render=False, as_of=date(2026, 11, 1))
        self.assertEqual([], errors)
        self.assertIn("registry diff rules and owner backlog gate skipped", "\n".join(warnings))
        self.assertIn("base unavailable", "\n".join(warnings))

    def test_permanent_rows_may_record_a_valid_bounded_extension(self) -> None:
        row = flag(lifecycle="ops_kill", decision="keep", extension=extension())
        row.pop("review_by")
        self.assertEqual([], validate_registry({"flags": [row], "ignore": [], "retired": []}, root=self.root))

    def test_unreadable_base_shape_warns_and_skips_all_diff_rules(self) -> None:
        self.backlog_base(count=1)
        with mock.patch("check_feature_flag_registry.load_base_registry", return_value={}):
            errors, warnings = check(self.root, check_render=False, as_of=date(2026, 11, 1))
        self.assertEqual([], errors)
        self.assertIn("registry diff rules and owner backlog gate skipped", "\n".join(warnings))

    def test_live_ramps_do_not_count_as_owner_debt_until_grace_passes(self) -> None:
        rows = [
            flag(),
            flag("LIVE_ENABLED", ramp=ramp_plan(done_by="2026-11-08")),
            flag("GRACE_ENABLED", ramp=ramp_plan(done_by="2026-11-01")),
            flag("EXTENDED_ENABLED", ramp=ramp_plan(done_by="2026-11-01"), extension=extension()),
        ]
        self.assertEqual({"tester": 1}, owner_backlog({"flags": rows}, date(2026, 11, 8)))
        self.assertEqual({"tester": 2}, owner_backlog({"flags": rows}, date(2026, 11, 9)))
        self.assertEqual({"tester": 4}, owner_backlog({"flags": rows}, date(2026, 11, 23)))

    def test_one_overdue_ramp_blocks_only_its_owners_new_rollout(self) -> None:
        rows = self.backlog_base(count=1, ramp=ramp_plan(done_by="2026-11-01"))
        self.write_flags(rows + [flag("OTHER_ENABLED", owner="other")])
        self.assertEqual([], check(self.root, check_render=False, as_of=date(2026, 11, 9))[0])
        self.write_flags(rows + [flag("NEW_ENABLED", owner="other / tester", ramp=ramp_plan(done_by="2026-11-15"))])
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 9))
        self.assertIn("owner=tester has an overdue rollout", "\n".join(errors))

    def test_owner_gate_uses_live_ramps_at_the_requested_date(self) -> None:
        rows = self.backlog_base(ramp=ramp_plan(done_by="2026-11-01"))
        self.write_flags(rows + [flag("NEW_ENABLED")])
        self.assertEqual([], check(self.root, check_render=False, as_of=date(2026, 11, 8))[0])
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 9))
        self.assertIn("NEW_ENABLED: owner=tester had 2 unramped flags", "\n".join(errors))

    def test_new_rows_with_account_owner_tokens_are_refused(self) -> None:
        rows = self.backlog_base(count=1, owner="auditfix")
        for owner in (
            "  DAZHENG (backend) ", "dazheng / auditfix", "auditfix,dazheng",
            "auditfix and dazheng", "auditfix & dazheng", "auditfix+dazheng", "auditfix|dazheng",
        ):
            for lifecycle in ("rollout", "ops_kill", "config_switch"):
                with self.subTest(owner=owner, lifecycle=lifecycle):
                    row = flag("NEW_ENABLED", owner=owner, lifecycle=lifecycle)
                    if lifecycle != "rollout":
                        row.pop("review_by")
                    self.write_flags(rows + [row])
                    self.assertIn("NEW_ENABLED: owner names an account; name the owning lane or area", self.errors())

    def test_new_row_with_lane_owner_passes(self) -> None:
        rows = self.backlog_base(count=1, owner="auditfix")
        self.write_flags(rows + [flag("NEW_ENABLED", owner="auditfix")])
        self.assertEqual([], self.errors())

    def test_existing_rows_with_account_tokens_are_not_newly_refused(self) -> None:
        rows = self.backlog_base(count=1, owner="dazheng")
        for owner in ("dazheng", "dazheng / auditfix", "auditfix,dazheng", "auditfix and dazheng"):
            with self.subTest(owner=owner):
                self.write_flags([dict(rows[0], owner=owner)])
                self.assertEqual([], self.errors())

    def test_owner_tokens_preserve_multiword_lanes_and_deduplicate(self) -> None:
        self.assertEqual(
            ("auditfix", "two-lane lead", "backlog-refactor", "omi-pipeline"),
            owner_tokens(" AUDITFIX (sweep) / two-lane lead, backlog-refactor & omi-pipeline + AUDITFIX | auditfix AND auditfix "),
        )
        self.assertEqual(("candy lane", "research-and-development"), owner_tokens("candy lane/research-and-development"))

    def test_shared_debt_counts_once_for_each_distinct_lane(self) -> None:
        rows = [flag(owner="auditfix / backlog-refactor / AUDITFIX"), flag("OTHER_ENABLED", owner="backlog-refactor")]
        self.assertEqual({"auditfix": 1, "backlog-refactor": 2}, owner_backlog({"flags": rows}))

    def test_shared_owner_cap_checks_base_and_new_rows_by_lane_token(self) -> None:
        rows = self.backlog_base(owner="other / auditfix")
        self.write_flags(rows + [flag("NEW_ENABLED", owner="fresh and auditfix")])
        self.assertIn("NEW_ENABLED: owner=auditfix had 2 unramped flags", "\n".join(self.errors()))
        rows = self.backlog_base(count=1, owner="other / auditfix")
        self.write_flags(rows + [flag("NEW_ENABLED", owner="fresh / auditfix"), flag("ANOTHER_ENABLED", owner="auditfix, fresh")])
        self.assertIn("owner=auditfix would have 3 unramped flags", "\n".join(self.errors()))

    def test_unrelated_ops_kill_must_default_on_before_and_after_november_29(self) -> None:
        row = flag(lifecycle="ops_kill", decision="keep", fail="closed")
        row.pop("review_by")
        registry = {"flags": [row], "ignore": [], "retired": []}
        for as_of in (date(2026, 11, 29), date(2026, 11, 30)):
            self.assertIn(
                f"EXAMPLE_ENABLED: ops_kill must default on (fail: open; off is the kill); {DEFAULT_OFF_HELP}",
                validate_registry(registry, root=self.root, as_of=as_of),
            )
        # The remedy never points at the config_switch escape hatch (dark-code ruling, David 2026-12-18).
        self.assertNotIn("config_switch", DEFAULT_OFF_HELP)
        for fail in ("open", "inverted"):
            registry["flags"][0]["fail"] = fail
            self.assertEqual([], validate_registry(registry, root=self.root))

    def test_dec_btr_001_ops_kill_controls_remain_valid_after_november_29(self) -> None:
        rows = [
            flag(key, lifecycle="ops_kill", decision="keep", fail="closed")
            for key in ("PARAKEET_STREAM_ALLOCATION_PERCENT", "PARAKEET_WINDOW_ALLOCATION_PERCENT")
        ]
        for row in rows:
            row.pop("review_by")
        registry = {"flags": rows, "ignore": [], "retired": []}
        with mock.patch("feature_flag_registry.ROOT", self.root):
            self.assertEqual([], validate_registry(registry, root=self.root, as_of=date(2026, 11, 30)))
            rows[0]["lifecycle"] = "config_switch"
            self.assertIn(
                "remove stale ops_kill default-off allowlist entries: PARAKEET_STREAM_ALLOCATION_PERCENT",
                validate_registry(registry, root=self.root, as_of=date(2026, 11, 30)),
            )

    def test_ops_kill_allowlist_stale_entries_fail_only_at_real_root(self) -> None:
        registry = {"flags": [flag()], "ignore": [], "retired": []}
        with mock.patch("feature_flag_registry.OPS_KILL_DEFAULT_OFF_ALLOWLIST", {"GONE_ENABLED"}):
            self.assertEqual([], validate_registry(registry, root=self.root))
            with mock.patch("feature_flag_registry.ROOT", self.root):
                self.assertIn("remove stale ops_kill default-off allowlist entries: GONE_ENABLED", validate_registry(registry, root=self.root))

    def test_keep_and_with_legacy_rollouts_warn_about_lifecycle(self) -> None:
        self.write_flags([flag(decision="keep"), flag("LEGACY_ENABLED", decision="with_legacy", terminal="off")])
        errors, warnings = check(self.root, check_render=False, as_of=date(2026, 11, 1))
        self.assertEqual([], errors)
        self.assertIn("EXAMPLE_ENABLED: rollout row decided keep; relabel config_switch or ops_kill", warnings)
        self.assertIn("LEGACY_ENABLED: rollout row decided keep; relabel config_switch or ops_kill", warnings)

    def test_flag_budget_review_dates_are_reported_and_never_fail(self) -> None:
        # ADR 0009 rows: a passed review_by is listed for its owner on the tracking issue, not turned into an error.
        self.write_flags([flag(review_by="2027-01-01")])
        names = {
            "SEEDED_NAME": {"seeded": "2026-10-25"},
            "SLOT_NAME": {"replaces": "OLD_NAME", "owner": "lane", "review_by": "2026-01-01"},
            "PAST_NAME": {"owner": "sync lane", "review_by": "2026-11-30"},
            "TODAY_NAME": {"owner": "batch | lane", "review_by": "2026-12-01"},
            "SOON_NAME": {"owner": "stt lane", "review_by": "2026-12-04"},
            "LATER_NAME": {"owner": "stt lane", "review_by": "2026-12-05"},
            "UNDATED_NAME": {"owner": "stt lane"},
        }
        self.write("backend/config/flag_budget.json", json.dumps({"budget": 2, "names": names}))
        output = StringIO()
        with redirect_stdout(output):
            errors, _ = check(self.root, check_render=False, as_of=date(2026, 12, 1))
        self.assertEqual([], errors)
        lines = [line for line in output.getvalue().splitlines() if line.startswith("FLAG_BUDGET_")]
        self.assertEqual(
            [
                'FLAG_BUDGET_DUE_SOON {"name": "SOON_NAME", "owner": "stt lane", "review_by": "2026-12-04"}',
                'FLAG_BUDGET_DUE_SOON {"name": "TODAY_NAME", "owner": "batch | lane", "review_by": "2026-12-01"}',
                'FLAG_BUDGET_PAST_DUE {"name": "PAST_NAME", "owner": "sync lane", "review_by": "2026-11-30"}',
            ],
            lines,
        )
        body, needs_tracking = render_deadlines(output.getvalue(), "https://example.org/registry")
        self.assertTrue(needs_tracking)
        self.assertIn("## Pipeline flag budget reviews", body)
        self.assertIn("- ` PAST_NAME ` — owner ` sync lane `, review_by 2026-11-30 (passed).", body)
        self.assertIn("- ` TODAY_NAME ` — owner ` batch | lane `, review_by 2026-12-01 (approaching).", body)
        self.assertNotIn("LATER_NAME", body)
        self.assertNotIn("SLOT_NAME", body)
        self.assertNotIn("No feature flag deadlines", body)

        (self.root / "backend/config/flag_budget.json").unlink()
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual([], check(self.root, check_render=False, as_of=date(2026, 12, 1))[0])
        self.assertNotIn("FLAG_BUDGET_", output.getvalue())

    def test_due_soon_tracking_issue_creates_then_updates_same_issue(self) -> None:
        self.write_flags([
            flag(owner="Owner | rollout & release", review_by="2026-11-02"),
            flag("LATER_ENABLED", owner="Another lane", review_by="2026-11-03"),
        ])
        registry_url = "https://github.com/BasedHardware/omi/blob/main/backend/docs/feature-flag-registry.md"
        endpoint = "repos/BasedHardware/omi/issues"

        def render_on(day: int) -> tuple[str, bool]:
            output = StringIO()
            with redirect_stdout(output):
                errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, day))
            self.assertEqual([], errors)
            return render_deadlines(output.getvalue(), registry_url)

        body, has_deadlines = render_on(7)
        self.assertTrue(has_deadlines)
        self.assertIn("EXAMPLE_ENABLED", body)
        self.assertIn("owner ` Owner | rollout & release `, due 2026-11-02, grace ends 2026-11-10 UTC", body)
        self.assertIn("ramp, retire, or add one extension", body)
        self.assertIn(registry_url, body)
        self.assertNotIn("LATER_ENABLED", body)

        issue = {"number": 42, "title": "Renamed by a maintainer", "body": body, "state": "open"}
        with mock.patch("report_feature_flag_deadlines.github_api") as api:
            api.side_effect = ["[[]]", "{}", json.dumps([[], [issue]]), "{}"]
            sync_issue("BasedHardware/omi", body, has_deadlines)
            updated_body, has_deadlines = render_on(8)
            self.assertIn("LATER_ENABLED", updated_body)
            self.assertIn("owner ` Another lane `", updated_body)
            sync_issue("BasedHardware/omi", updated_body, has_deadlines)
        lookup = mock.call(
            f"{endpoint}?state=all&creator=github-actions%5Bbot%5D&per_page=100",
            "--paginate",
            "--slurp",
        )
        self.assertEqual([
            lookup,
            mock.call(endpoint, "--method", "POST", payload={"title": TITLE, "body": body}),
            lookup,
            mock.call(f"{endpoint}/42", "--method", "PATCH", payload={"body": updated_body}),
        ], api.call_args_list)

    def test_machine_reports_dates_counts_and_dark_age_boundaries(self) -> None:
        self.write_flags([
            flag("SOON_ENABLED", review_by="2026-11-02", ramp=ramp_plan(done_by="2026-11-01")),
            flag("LATER_ENABLED", review_by="2026-11-03"),
            flag("BOUNDARY_ENABLED", created="2026-10-18", fail="closed"),
            flag("OPEN_ENABLED", fail="open"),
            flag("DECIDED_ENABLED", decision="ship"),
        ])
        output = StringIO()
        with redirect_stdout(output):
            errors, _ = check(self.root, check_render=False, as_of=date(2026, 11, 7))
        self.assertEqual([], errors)
        lines = output.getvalue().splitlines()
        self.assertIn("FLAG_DUE_SOON key=SOON_ENABLED owner=tester kind=review due=2026-11-02 breaks=2026-11-10", lines)
        self.assertIn("FLAG_DUE_SOON key=SOON_ENABLED owner=tester kind=ramp due=2026-11-01 breaks=2026-11-09", lines)
        self.assertFalse(any("FLAG_DUE_SOON key=LATER_ENABLED" in line for line in lines))
        self.assertIn("FLAG_OVERDUE_COUNT n=2", lines)  # Each row counted once, even with two deadlines.
        self.assertIn("FLAG_DARK_OVER_14D n=3", lines)
        output = StringIO()
        with redirect_stdout(output):
            check(self.root, check_render=False, as_of=date(2026, 11, 1))
        self.assertIn("FLAG_DARK_OVER_14D n=2", output.getvalue())  # Exactly 14 days is excluded.
        output = StringIO()
        with redirect_stdout(output):
            check(self.root, check_render=False, as_of=date(2026, 11, 9))
        self.assertIn("FLAG_OVERDUE_COUNT n=1", output.getvalue())  # SOON's ramp already fails.

    def test_machine_due_soon_uses_extension_date(self) -> None:
        self.write_flags([flag(review_by="2026-11-01", ramp=ramp_plan(done_by="2026-11-01"), extension=extension())])
        output = StringIO()
        with redirect_stdout(output):
            check(self.root, check_render=False, as_of=date(2026, 11, 20))
        self.assertIn("kind=review due=2026-11-15 breaks=2026-11-23", output.getvalue())
        self.assertIn("kind=ramp due=2026-11-15 breaks=2026-11-23", output.getvalue())

    def test_cli_as_of_prints_machine_report_before_deadline_errors(self) -> None:
        self.write_flags([flag(review_by="2026-11-01")])
        checker = Path(__file__).with_name("check_feature_flag_registry.py")
        import sys
        result = subprocess.run(
            [sys.executable, str(checker), "--root", str(self.root), "--skip-render", "--as-of", "2026-11-09"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        self.assertEqual(1, result.returncode)
        self.assertLess(result.stdout.index("FLAG_OVERDUE_COUNT"), result.stdout.index("review overdue beyond"))

    def test_rendered_rules_and_overdue_respect_row_extension(self) -> None:
        registry = {"flags": [flag(review_by="2026-11-01", extension=extension())], "ignore": [], "retired": []}
        early = render(self.root, registry, date(2026, 11, 10))
        late = render(self.root, registry, date(2026, 11, 16))
        self.assertIn("None as of 2026-11-10.", early)
        self.assertIn("review_by 2026-11-01; effective due 2026-11-15", late)
        self.assertIn("One `extension: {until, reason, by, granted}` per row", early)
        self.assertIn("pure code changes with a clean revert", early)
        self.assertNotIn("review_overdue", early)

    def test_duplicate_ramp_declarations_fail_across_sources(self) -> None:
        self.write(
            "backend/service.py",
            "import os\nNAME = 'EXAMPLE_ENABLED'\nos.getenv(NAME)\nos.getenv('EXAMPLE_PERCENT')\nos.getenv('EXAMPLE_UID_ALLOWLIST')\n",
        )
        self.write(
            "config/feature-flags.yaml",
            self.yaml([
                flag(),
                flag("EXAMPLE_PERCENT", created="2026-09-30"),
                flag("EXAMPLE_UID_ALLOWLIST", created="2026-09-30"),
            ]),
        )
        self.write(
            "backend/deploy/runtime_env/_base.yaml",
            "environment_shared:\n  gke:\n    backend-listen:\n      env:\n        EXAMPLE_PERCENT:\n          value: '10'\n        EXAMPLE_UID_ALLOWLIST:\n          value: 'uid'\n",
        )
        self.write(
            "backend/charts/backend-listen/prod_omi_backend_listen_values.yaml",
            "env:\n  - name: EXAMPLE_PERCENT\n    value: '10'\n  - name: EXAMPLE_UID_ALLOWLIST\n    value: 'uid'\n",
        )
        self.write(
            ".github/actions/deploy/action.yml",
            'run: gcloud run services update backend-listen --update-env-vars "EXAMPLE_PERCENT=10,EXAMPLE_UID_ALLOWLIST=uid"\n',
        )
        errors, _ = check(self.root, check_render=False, as_of=date(2026, 10, 1))
        self.assertIn("duplicate declaration: EXAMPLE_PERCENT for backend-listen/prod", "\n".join(errors))
        self.assertIn("duplicate declaration: EXAMPLE_UID_ALLOWLIST for backend-listen/prod", "\n".join(errors))

    def duplicate_fixture(self, key="EXAMPLE_PERCENT") -> None:
        self.write_flags([flag(key, created="2026-11-07", ramp=ramp_plan(done_by="2026-11-15"))])

    def manifest_flag(
        self,
        filename="_base.yaml",
        *,
        workload="backend-listen",
        value="10",
        runtime="gke",
        key="EXAMPLE_PERCENT",
        values_file=None,
    ) -> None:
        header = "environment_shared" if filename == "_base.yaml" else "overlay"
        if runtime == "gke":
            link = f"      values_file: {values_file}\n" if values_file else ""
            body = f"  gke:\n    {workload}:\n{link}      env:\n        {key}: {{value: '{value}'}}\n"
        else:
            body = (
                f"  cloud_run:\n    services:\n      {workload}:\n        env:\n          {key}: {{value: '{value}'}}\n"
            )
        self.write(f"backend/deploy/runtime_env/{filename}", f"{header}:\n{body}")

    def chart_flag(
        self, env="prod", *, filename=None, workload="backend-listen", key="EXAMPLE_PERCENT", value="10"
    ) -> str:
        path = f"backend/charts/{workload}/{filename or env + '_omi_' + workload.replace('-', '_') + '_values.yaml'}"
        self.write(path, f"env:\n  - name: {key}\n    value: '{value}'\n")
        return path

    def test_base_and_overlay_compose_one_logical_source(self) -> None:
        self.duplicate_fixture()
        self.manifest_flag()
        self.manifest_flag("dev.overlay.yaml", value="0")
        self.manifest_flag("prod.overlay.yaml", value="100")
        self.assertEqual([], self.errors())

    def test_unlinked_gke_and_chart_fail_without_allowlist(self) -> None:
        # A formerly excepted key fails too: there is no key-specific escape hatch.
        key = "AUDIO_ARCHIVE_PERCENT"
        self.duplicate_fixture(key)
        self.manifest_flag("prod.overlay.yaml", key=key)
        chart = self.chart_flag(key=key)
        self.assertEqual(
            [
                f"duplicate declaration: {key} for backend-listen/prod appears in "
                f"{chart}, backend/deploy/runtime_env#backend-listen: keep one source, "
                "or declare it in the manifest gke section that validates this chart"
            ],
            self.errors(),
        )
        import check_feature_flag_registry as checker

        self.assertFalse(any(name.startswith("DUPLICATE_DECLARATION_ALLOWLIST") for name in vars(checker)))
        self.assertNotIn("DUPLICATE_DECLARATION_ALLOWLIST", Path(checker.__file__).read_text())

    def test_gke_and_its_values_file_chart_are_one_validated_source(self) -> None:
        self.duplicate_fixture()
        self.manifest_flag(values_file="backend/charts/backend-listen/{env}_omi_backend_listen_values.yaml")
        self.manifest_flag("prod.overlay.yaml", value="100")
        self.chart_flag("dev")
        self.chart_flag("prod", value="100")
        self.assertEqual([], self.errors())

    def test_gke_pointing_to_different_chart_does_not_exempt_unlinked_chart(self) -> None:
        self.duplicate_fixture()
        self.manifest_flag("prod.overlay.yaml", values_file="backend/charts/backend-listen/prod_other_values.yaml")
        self.chart_flag()
        self.chart_flag(filename="prod_other_values.yaml")
        errors = self.errors()
        self.assertEqual(1, len(errors))
        self.assertIn("duplicate declaration: EXAMPLE_PERCENT for backend-listen/prod", errors[0])
        self.assertIn("prod_omi_backend_listen_values.yaml", errors[0])

    def test_values_file_override_is_environment_scoped(self) -> None:
        self.duplicate_fixture()
        self.manifest_flag(values_file="backend/charts/backend-listen/{env}_omi_backend_listen_values.yaml")
        self.manifest_flag("prod.overlay.yaml", values_file="backend/charts/backend-listen/prod_override_values.yaml")
        self.chart_flag("dev")
        self.chart_flag("prod")
        self.chart_flag(filename="prod_override_values.yaml")
        errors = self.errors()
        self.assertEqual(1, len(errors))
        self.assertIn("for backend-listen/prod", errors[0])

    def test_values_file_pairing_does_not_depend_on_chart_directory_or_service_list(self) -> None:
        self.duplicate_fixture()
        chart = "backend/charts/shared/prod_custom_values.yaml"
        self.manifest_flag("prod.overlay.yaml", workload="custom-worker", values_file=chart)
        self.write(chart, "env:\n  - name: EXAMPLE_PERCENT\n    value: '10'\n")
        self.assertEqual([], self.errors())
        self.write(
            ".github/actions/deploy/action.yml",
            "run: gcloud run services update custom-worker --project based-hardware --update-env-vars EXAMPLE_PERCENT=10\n",
        )
        self.assertEqual([], self.errors())

    def test_values_file_without_env_prefix_is_paired_in_each_referenced_environment(self) -> None:
        self.duplicate_fixture()
        chart = "backend/charts/shared/values.yaml"
        self.manifest_flag(workload="custom-worker", values_file=chart)
        self.write(chart, "env:\n  - name: EXAMPLE_PERCENT\n    value: '10'\n")
        self.assertEqual([], self.errors())
        from feature_flag_registry import extract_deploy_declarations

        declared = [item for item in extract_deploy_declarations(self.root) if item.path == chart]
        self.assertEqual(
            {("custom-worker", "dev"), ("custom-worker", "prod")},
            {(item.workload, item.environment) for item in declared},
        )

    def test_duplicate_identity_includes_platform_even_when_workload_name_matches(self) -> None:
        from feature_flag_registry import Declaration, duplicate_declaration_sources

        declarations = [
            Declaration("EXAMPLE_PERCENT", platform + ".yaml", 1, platform, "backend-listen", "dev", platform)
            for platform in ("gke", "cloud_run_service", "cloud_run_job", "desktop", "action")
        ]
        self.assertEqual({}, duplicate_declaration_sources(declarations))
        declarations.append(Declaration("EXAMPLE_PERCENT", "second.yaml", 1, "gke", "backend-listen", "dev", "second"))
        self.assertEqual(
            {("EXAMPLE_PERCENT", "gke", "backend-listen", "dev"): ["gke", "second"]},
            duplicate_declaration_sources(declarations),
        )

    def test_cloud_run_and_chart_are_different_workloads(self) -> None:
        self.duplicate_fixture()
        self.manifest_flag(workload="backend-listen", runtime="cloud_run")
        self.chart_flag()
        self.assertEqual([], self.errors())

    def test_chart_dev_and_prod_are_different_environments(self) -> None:
        self.duplicate_fixture()
        self.chart_flag("dev")
        self.chart_flag("prod")
        self.assertEqual([], self.errors())

    def test_two_charts_for_same_workload_and_environment_fail(self) -> None:
        self.duplicate_fixture()
        self.chart_flag()
        self.chart_flag(filename="prod_second_values.yaml")
        self.assertIn("duplicate declaration: EXAMPLE_PERCENT for backend-listen/prod", "\n".join(self.errors()))

    def test_two_gke_charts_still_fail_alongside_same_named_cloud_run_action(self) -> None:
        self.duplicate_fixture()
        first = self.chart_flag("dev")
        second = self.chart_flag("dev", filename="dev_second_values.yaml")
        self.write(
            ".github/actions/deploy/action.yml",
            "run: gcloud run services update backend-listen --project based-hardware-dev --update-env-vars EXAMPLE_PERCENT=10\n",
        )
        errors = self.errors()
        self.assertEqual(1, len(errors))
        self.assertIn("for backend-listen/dev", errors[0])
        self.assertIn(first, errors[0])
        self.assertIn(second, errors[0])
        self.assertNotIn(".github/actions/", errors[0])

    def test_cloud_run_action_and_same_named_gke_chart_are_different_platforms(self) -> None:
        self.duplicate_fixture()
        self.chart_flag()
        self.write(
            ".github/actions/deploy/action.yml",
            "run: gcloud run services update backend-listen --project based-hardware-dev --update-env-vars EXAMPLE_PERCENT=10\n",
        )
        self.assertEqual([], self.errors())
        self.chart_flag("dev")
        self.assertEqual([], self.errors())
        from feature_flag_registry import extract_action_declarations, extract_deploy_declarations

        self.assertEqual({"cloud_run_service"}, {item.platform for item in extract_action_declarations(self.root)})
        self.assertEqual({"gke"}, {item.platform for item in extract_deploy_declarations(self.root)})

    def test_action_uses_its_command_not_another_target_in_the_step(self) -> None:
        self.duplicate_fixture()
        self.manifest_flag("dev.overlay.yaml", runtime="cloud_run")
        self.write(
            ".github/actions/deploy/action.yml",
            "run: |\n  gcloud run services update other --update-env-vars OTHER=0\n"
            "  gcloud run services update backend-listen --update-env-vars EXAMPLE_PERCENT=10 --project based-hardware-dev\n",
        )
        self.assertIn(
            "duplicate declaration: EXAMPLE_PERCENT for cloud_run/services/backend-listen/dev", "\n".join(self.errors())
        )

    def test_inline_chart_entry_is_a_declaration(self) -> None:
        self.duplicate_fixture()
        self.manifest_flag("prod.overlay.yaml")
        self.write(
            "backend/charts/backend-listen/prod_omi_backend_listen_values.yaml",
            "env:\n  - {name: EXAMPLE_PERCENT, value: '10'}\n",
        )
        self.assertIn("duplicate declaration: EXAMPLE_PERCENT for backend-listen/prod", "\n".join(self.errors()))

    def test_quoted_compact_and_merged_unlinked_manifest_entries_are_declarations(self) -> None:
        self.duplicate_fixture()
        self.chart_flag()
        for body in (
            "overlay: {gke: {backend-listen: {env: {'EXAMPLE_PERCENT': {value: '10'}}}}}\n",
            "shared: &flags {EXAMPLE_PERCENT: {value: '10'}}\noverlay:\n  gke:\n    backend-listen:\n      env:\n        <<: *flags\n",
        ):
            with self.subTest(body=body):
                self.write("backend/deploy/runtime_env/prod.overlay.yaml", body)
                self.assertIn(
                    "duplicate declaration: EXAMPLE_PERCENT for backend-listen/prod", "\n".join(self.errors())
                )

    def test_action_files_remain_distinct_sources(self) -> None:
        self.duplicate_fixture()
        for name in ("first", "second"):
            self.write(
                f".github/actions/{name}/action.yml",
                "run: gcloud run services update backend --project based-hardware --update-env-vars EXAMPLE_PERCENT=10\n",
            )
        errors = self.errors()
        self.assertEqual(1, len(errors))
        self.assertIn("for cloud_run/services/backend/prod", errors[0])

    def test_cli_as_of_controls_expired_review_date(self) -> None:
        import sys

        self.write_flags([flag(review_by="2026-10-13")])
        command = [
            sys.executable,
            str(Path(__file__).with_name("check_feature_flag_registry.py")),
            "--root",
            str(self.root),
            "--skip-render",
            "--as-of",
        ]
        early = subprocess.run(command + ["2026-10-20"], capture_output=True, text=True)
        self.assertEqual(0, early.returncode, early.stdout + early.stderr)
        late = subprocess.run(command + ["2026-11-21"], capture_output=True, text=True)
        self.assertEqual(1, late.returncode)
        self.assertIn("review overdue beyond the 7-day grace: EXAMPLE_ENABLED", late.stderr)

    def test_rendered_overdue_list_uses_explicit_as_of_date(self) -> None:
        registry = {"flags": [flag(review_by="2026-10-15")], "ignore": [], "retired": []}
        early = render(self.root, registry, date(2026, 9, 24))
        late = render(self.root, registry, date(2026, 11, 1))
        self.assertIn("None as of 2026-09-24.", early)
        self.assertIn("`EXAMPLE_ENABLED` — review_by 2026-10-15", late)
        self.assertNotIn("`EXAMPLE_ENABLED` — review_by", early)

    def test_rendered_doc_mismatch_requires_regeneration(self) -> None:
        self.write("backend/docs/feature-flag-registry.md", "<!-- feature-flag-registry as-of: 2026-09-24 -->\nstale\n")
        self.assertIn("rendered doc drift", "\n".join(check(self.root, as_of=date(2026, 10, 1))[0]))

    def test_renderer_resolves_shared_cohort_mapping(self) -> None:
        tree = _parse_mapping(
            'first:\n  <<: &cohort {"FLAG": {"value": "true", "category": "rollout"}}\nsecond:\n  <<: *cohort\n  OTHER: literal\n'
        )
        self.assertEqual(tree['first']['FLAG'], {'value': 'true', 'category': 'rollout'})
        self.assertEqual(tree['second']['FLAG'], tree['first']['FLAG'])
        self.assertEqual(tree['second']['OTHER'], 'literal')

    def test_renderer_shows_inherited_and_chart_values_and_explicit_empty_literals(self) -> None:
        self.write(
            "backend/deploy/runtime_env/_base.yaml",
            "environment_shared:\n  gke:\n    backend-listen:\n      env:\n        EXAMPLE_ENABLED:\n          value: 'true'\n        EMPTY_ENABLED:\n          value: ''\n",
        )
        self.write(
            "backend/deploy/runtime_env/prod.overlay.yaml",
            "overlay:\n  gke:\n    backend-listen:\n      env:\n        EXAMPLE_ENABLED:\n          value: 'false'\n",
        )
        self.write(
            "backend/charts/backend-listen/prod_omi_backend_listen_values.yaml",
            "env:\n  - name: EXAMPLE_ENABLED\n    value: 'true'\n",
        )
        registry = {"flags": [flag(), flag("EMPTY_ENABLED")], "ignore": [], "retired": []}
        output = render(self.root, registry, date(2026, 9, 24))
        self.assertIn("| _base | dev | prod |", output)
        example = next(line for line in output.splitlines() if line.startswith("| `EXAMPLE_ENABLED` |"))
        cells = [part.strip() for part in example.strip("|").split("|")]
        self.assertEqual(cells[5], "true")
        self.assertEqual(cells[6], "true")
        self.assertIn("false", cells[7])
        self.assertIn("true", cells[7])
        self.assertIn("(chart)", cells[7])
        empty = next(line for line in output.splitlines() if line.startswith("| `EMPTY_ENABLED` |"))
        self.assertIn("''", empty)

    def test_renderer_indexes_deploy_action_env_overlays(self) -> None:
        self.write(
            ".github/actions/sync-backfill-lifecycle/action.yml",
            'run: |\n  echo "sync_backfill_env_vars<<EOF"\n'
            '  echo "SYNC_BACKFILL_ROUTING_ENABLED=true"\n  echo "EOF"\n'
            '  gcloud run services update backend-sync --update-env-vars "SYNC_BACKFILL_EXTRA_ENABLED=on"\n',
        )
        self.write(
            ".github/workflows/deploy-backend-prod.yml",
            'run: gcloud run services update backend-sync --update-env-vars "PROD_ACTION_KILL=false"\n',
        )
        index = _deploy_index(self.root)
        self.assertEqual(index["dev"]["sync-backfill-lifecycle (action)"]["SYNC_BACKFILL_ROUTING_ENABLED"], "true")
        self.assertEqual(index["prod"]["sync-backfill-lifecycle (action)"]["SYNC_BACKFILL_EXTRA_ENABLED"], "on")
        self.assertEqual(index["prod"]["deploy-backend-prod (action)"]["PROD_ACTION_KILL"], "false")
        self.assertNotIn("PROD_ACTION_KILL", index["dev"].get("deploy-backend-prod (action)", {}))

    def test_experiment_requires_prereg(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment")]))
        self.assertIn("prereg is required for experiments", "\n".join(self.errors()))

    def test_kill_decision_experiment_is_exempt_from_prereg(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment", decision="kill")]))
        self.assertEqual(self.errors(), [])

    def test_experiment_still_requires_review_by(self) -> None:
        self.write("docs/prereg/example.md", "# prereg\n")
        entry = flag(lifecycle="experiment", prereg="docs/prereg/example.md")
        del entry["review_by"]
        self.write("config/feature-flags.yaml", self.yaml([entry]))
        self.assertIn("review_by is required for experiment/rollout", "\n".join(self.errors()))

    def test_null_or_empty_prereg_fails_validation(self) -> None:
        for value in (None, ""):
            with self.subTest(prereg=value):
                self.write("config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment", prereg=value)]))
                self.assertIn("prereg must be a nonempty repo-relative path", "\n".join(self.errors()))
        self.write("config/feature-flags.yaml", self.yaml([flag(prereg=None)]))
        self.assertIn("prereg must be a nonempty repo-relative path", "\n".join(self.errors()))

    def test_prereg_must_be_relative_inside_root_and_exist(self) -> None:
        self.write("docs/prereg/example.md", "# prereg\n")
        self.write(
            "config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment", prereg="docs/prereg/missing.md")])
        )
        self.assertIn("prereg file does not exist", "\n".join(self.errors()))
        self.write("config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment", prereg="/etc/passwd")]))
        self.assertIn("prereg must be a repo-relative path", "\n".join(self.errors()))
        self.write("config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment", prereg="../outside.md")]))
        self.assertIn("prereg escapes the repository root", "\n".join(self.errors()))
        self.write(
            "config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment", prereg="docs/prereg/example.md")])
        )
        self.assertEqual(self.errors(), [])

    def test_prereg_tracked_at_head_counts_in_sparse_checkout(self) -> None:
        # Cone-mode sparse checkouts do not materialise out-of-cone paths: a
        # prereg doc committed at HEAD but absent from the working tree is
        # still valid evidence and must not fail the registry check.
        self.write("docs/prereg/example.md", "# prereg\n")
        self.write(
            "config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment", prereg="docs/prereg/example.md")])
        )
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        commit_env_identity = [
            "-c",
            "user.email=flags@example.test",
            "-c",
            "user.name=Flag Tests",
        ]
        subprocess.run(["git", "-C", str(self.root), *commit_env_identity, "add", "-A"], check=True, env=env)
        subprocess.run(
            ["git", "-C", str(self.root), *commit_env_identity, "commit", "-qm", "fixture"], check=True, env=env
        )
        (self.root / "docs/prereg/example.md").unlink()
        self.assertEqual(self.errors(), [])
        # A path in neither the working tree nor HEAD still fails closed.
        self.write(
            "config/feature-flags.yaml",
            self.yaml([flag(lifecycle="experiment", prereg="docs/prereg/never-committed.md")]),
        )
        self.assertIn("prereg file does not exist", "\n".join(self.errors()))

    def test_running_experiments_table_links_prereg_and_marks_overdue(self) -> None:
        running = flag(lifecycle="experiment", prereg="docs/prereg/example.md", review_by="2026-10-15")
        killed = flag(
            "KILLED_EXPERIMENT_ENABLED", lifecycle="experiment", decision="kill", prereg="docs/prereg/killed.md"
        )
        registry = {"flags": [running, killed], "ignore": [], "retired": []}
        early = render(self.root, registry, date(2026, 9, 24))
        late = render(self.root, registry, date(2026, 11, 1))
        self.assertLess(early.index("## Running experiments"), early.index("## Overdue for a decision"))
        section = early.split("## Running experiments", 1)[1].split("## Overdue for a decision", 1)[0]
        self.assertIn(
            "| `EXAMPLE_ENABLED` | on | tester | [docs/prereg/example.md](../../docs/prereg/example.md) | 2026-10-15 |",
            section,
        )
        self.assertNotIn("KILLED_EXPERIMENT_ENABLED", section)
        late_section = late.split("## Running experiments", 1)[1].split("## Overdue for a decision", 1)[0]
        self.assertIn("2026-10-15 OVERDUE", late_section)

    def test_fresh_render_with_running_experiments_has_no_drift(self) -> None:
        self.write("docs/prereg/example.md", "# prereg\n")
        self.write(
            "config/feature-flags.yaml", self.yaml([flag(lifecycle="experiment", prereg="docs/prereg/example.md")])
        )
        registry = load_registry(self.root / "config/feature-flags.yaml")
        self.write("backend/docs/feature-flag-registry.md", render(self.root, registry, date(2026, 9, 24)))
        self.assertEqual(check(self.root, as_of=date(2026, 10, 1))[0], [])

    def test_retired_name_must_not_be_read_and_is_exempt_from_stale(self) -> None:
        old = {
            "key": "old-kill-v1",
            "kind": "posthog",
            "retired": "2026-09-24",
            "reason": "Superseded",
            "posthog": {"row": "delete"},
        }
        self.write("config/feature-flags.yaml", self.yaml([flag()], retired=[old]))
        self.assertEqual(self.errors(), [])
        self.write("backend/other.py", "OLD_FLAG_KEY = 'old-kill-v1'\n")
        self.assertIn("retired name reintroduced: old-kill-v1", "\n".join(self.errors()))

    def test_retired_env_and_hardcoded_omit_posthog_and_duplicates_fail(self) -> None:
        hardcoded = {"key": "oldPrefKey", "kind": "hardcoded", "retired": "2026-09-26", "reason": "Removed"}
        self.write("config/feature-flags.yaml", self.yaml([flag()], retired=[hardcoded]))
        self.assertEqual(self.errors(), [])
        with_posthog = dict(hardcoded, posthog={"row": "delete"})
        self.write("config/feature-flags.yaml", self.yaml([flag()], retired=[with_posthog]))
        self.assertIn("retired hardcoded/env entries must omit posthog", "\n".join(self.errors()))
        bad_kind = {"key": "old-env-v1", "kind": "env", "retired": "2026-09-26", "reason": "Removed"}
        self.write("config/feature-flags.yaml", self.yaml([flag()], retired=[bad_kind]))
        self.assertEqual(self.errors(), [])
        self.write("backend/other.py", "import os\nos.getenv('old-env-v1')\n")
        self.assertIn("retired name reintroduced: old-env-v1", "\n".join(self.errors()))
        self.write("backend/other.py", "")
        duplicate = dict(hardcoded, key="EXAMPLE_ENABLED")
        self.write("config/feature-flags.yaml", self.yaml([flag()], retired=[duplicate]))
        self.assertIn("duplicate key or alias: EXAMPLE_ENABLED", "\n".join(self.errors()))


# Rows replayed from real history (config/feature-flags.yaml at 2026-12-17/18).
AUTO_FOLDER_ROW = {
    "key": "OMI_AUTO_FOLDER_ENABLED", "aliases": [], "kind": "env", "lifecycle": "config_switch",
    "surfaces": ["backend"], "fail": "closed", "owner": "Goal: Margin", "created": "2026-12-17",
    "terminal": "keep", "decision": "keep",
    "summary": "Default off; set true to restore the automatic LLM folder pick after conversation processing",
}
ADMISSION_DAY = date(2026, 12, 18)


def admitted(key: str, **overrides: object) -> dict[str, object]:
    """A fresh rollout row that passes everything but the admission gate."""
    entry = flag(key, owner="Goal: Pipeline", created="2026-12-18", review_by="2027-01-31",
                 ramp=ramp_plan(done_by="2027-01-15"))
    entry.update(overrides)
    return entry


def activation_ramp(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "done_by": "2027-01-15",
        "activation": "auto_open_on_deploy",
        "samples": 'sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="on"}[1h])) > 0',
    }
    fields.update(overrides)
    return ramp_plan(**fields)


class AdmissionGate(unittest.TestCase):
    """The dark-code admission gate (David 2026-12-18): every check fails on the mistake it was built for."""

    write = RegistryFixture.write
    yaml = staticmethod(RegistryFixture.yaml)
    commit_fixture = RegistryFixture.commit_fixture

    def setUp(self) -> None:
        git_env = mock.patch.dict(os.environ, clean_git_env(), clear=True)
        git_env.start()
        self.addCleanup(git_env.stop)
        temp = tempfile.TemporaryDirectory(prefix="omi-flag-admission-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, env=clean_git_env())
        legacy = flag("LEGACY_ENABLED", lifecycle="config_switch", decision="keep", owner="auditfix")
        legacy.pop("review_by")
        self.rows = [legacy]
        self.reads = ["LEGACY_ENABLED"]
        self.baseline = {
            "fail_closed": {"LEGACY_ENABLED": "config_switch"},
            "owners": {"LEGACY_ENABLED": "auditfix"},
            "unregistered_reads": ["GO_LEGACY_ENABLED"],
        }
        self.write("backend-go/cmd/legacy/main.go", 'package main\nimport "os"\nvar _ = os.Getenv("GO_LEGACY_ENABLED")\n')
        self.save()
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)

    def save(self) -> None:
        self.write("config/feature-flags.yaml", self.yaml(self.rows))
        self.write("backend/service.py", "import os\n" + "".join(f"os.getenv({key!r})\n" for key in self.reads))
        self.write(ADMISSION_BASELINE_PATH, json.dumps(self.baseline, indent=1))

    def add(self, *rows: dict[str, object]) -> str:
        self.rows += rows
        self.reads += [row["key"] for row in rows]
        self.save()
        return self.errors()

    def errors(self) -> str:
        with redirect_stdout(StringIO()):
            errors, _ = check(self.root, check_render=False, as_of=ADMISSION_DAY)
        return "\n".join(errors)

    def fast_errors(self, *paths: str) -> str:
        return "\n".join(check_fast(self.root, list(paths), "origin/main", as_of=ADMISSION_DAY))

    def test_base_fixture_is_clean(self) -> None:
        self.assertEqual("", self.errors())
        self.assertEqual("", self.fast_errors("config/feature-flags.yaml", "backend-go/cmd/legacy/main.go"))

    # --- replayed mistakes: each must fail ---

    def test_replayed_dec17_auto_folder_config_switch_fail_closed_fails(self) -> None:
        errors = self.add(dict(AUTO_FOLDER_ROW))
        self.assertIn("OMI_AUTO_FOLDER_ENABLED: a new fail: closed config_switch is refused", errors)
        self.assertIn("OMI_AUTO_FOLDER_ENABLED", self.fast_errors("config/feature-flags.yaml"))
        # Grandfathering it in the same diff is baseline growth.
        self.baseline["fail_closed"]["OMI_AUTO_FOLDER_ENABLED"] = "config_switch"
        self.save()
        self.assertIn("fail_closed growth is forbidden (OMI_AUTO_FOLDER_ENABLED)", self.errors())
        # Relabelling a grandfathered row keeps nothing: a rollout row cannot become a dark config_switch.
        self.baseline["fail_closed"].pop("OMI_AUTO_FOLDER_ENABLED")
        self.rows = [row for row in self.rows if row["key"] != "OMI_AUTO_FOLDER_ENABLED"]
        self.rows[0] = dict(self.rows[0], lifecycle="rollout", decision="pending", terminal="on",
                            review_by="2027-01-31", ramp=ramp_plan(done_by="2027-01-15"))
        self.save()
        self.assertIn("fail_closed LEGACY_ENABLED no longer matches the registry; delete it", self.errors())

    def test_replayed_unregistered_backend_go_flag_fails(self) -> None:
        path = "backend-go/cmd/apid/syncupload.go"
        self.write(path, 'package main\nimport "os"\nfunc on() bool { return os.Getenv("GO_BATCH_ROUTE_METRICS_ENABLED") == "true" }\n')
        self.assertIn(f"{path}:3: unregistered feature flag: GO_BATCH_ROUTE_METRICS_ENABLED", self.errors())
        self.assertIn("unregistered feature flag: GO_BATCH_ROUTE_METRICS_ENABLED", self.fast_errors(path))
        self.baseline["unregistered_reads"].append("GO_BATCH_ROUTE_METRICS_ENABLED")
        self.save()
        self.assertIn("unregistered_reads growth is forbidden (GO_BATCH_ROUTE_METRICS_ENABLED)", self.errors())
        # Tests and non-flag names stay out of scope; a grandfathered read passes.
        self.write(path, 'package main\nimport "os"\nvar _ = os.Getenv("FIRESTORE_PROJECT")\n')
        self.write("backend-go/cmd/apid/syncupload_test.go", 'package main\nvar _ = os.Getenv("GO_TEST_ONLY_ENABLED")\n')
        self.baseline["unregistered_reads"].remove("GO_BATCH_ROUTE_METRICS_ENABLED")
        self.save()
        self.assertEqual("", self.errors())

    def test_unregistered_dart_and_firestore_lever_flags_fail(self) -> None:
        dart = "app/lib/pages/home/home_page.dart"
        self.write(dart, "const on = bool.fromEnvironment('OMI_NEW_HOME_CARD_ENABLED');\nconst kill = 'x';\n"
                         "class K { static const killSwitchFlag = 'home_card_off'; }\n")
        levers = "backend/config/firestore_read_levers.py"
        self.write(levers, "KNOWN_LEVERS = frozenset({'new_dark_lever'})\nDEFAULT_PERCENTAGES = {'new_dark_lever': 0}\n")
        errors = self.errors()
        self.assertIn(f"{dart}:1: unregistered feature flag: OMI_NEW_HOME_CARD_ENABLED", errors)
        self.assertIn(f"{dart}:3: unregistered feature flag: home_card_off", errors)
        self.assertIn(f"{levers}:1: unregistered feature flag: FIRESTORE_READ_LEVERS.new_dark_lever", errors)
        self.assertIn("FIRESTORE_READ_LEVERS.new_dark_lever", self.fast_errors(levers))

    def test_replayed_fragmented_owner_on_new_row_fails(self) -> None:
        row = flag("NEW_CACHE_ENABLED", lifecycle="ops_kill", decision="keep", fail="open",
                   owner="Goal: Margin (Firestore)", created="2026-12-18")
        row.pop("review_by")
        errors = self.add(row)
        self.assertIn("NEW_CACHE_ENABLED: owner 'Goal: Margin (Firestore)' is not canonical", errors)
        # A grandfathered row may keep its old owner, but cannot move to another free-text one.
        self.rows[0]["owner"] = "margin"
        self.rows[1]["owner"] = "Goal: Margin"
        self.save()
        errors = self.errors()
        self.assertIn("LEGACY_ENABLED: owner 'margin' is not canonical", errors)
        self.assertNotIn("NEW_CACHE_ENABLED", errors)

    def test_replayed_prose_only_rollout_fail_closed_fails(self) -> None:
        errors = self.add(admitted("NEW_ROUTE_ENABLED"))
        self.assertIn(
            "NEW_ROUTE_ENABLED: fail: closed rollout outside config/feature-flag-admission-baseline.json lacks "
            "ramp.activation: auto_open_on_deploy or ramp.initial_percent >= 1, ramp.samples (PromQL)",
            errors,
        )
        self.rows[-1]["ramp"] = activation_ramp(samples="watch the dashboard for a day")
        self.save()
        self.assertIn("ramp.samples must be a PromQL query", self.errors())
        self.rows[-1]["ramp"] = activation_ramp(initial_percent=0)
        del self.rows[-1]["ramp"]["activation"]
        self.save()
        self.assertIn("ramp.initial_percent must be a number from 1 to 100", self.errors())

    def test_intent_without_verifiable_approval_or_with_a_past_date_fails(self) -> None:
        self.add(admitted("NEW_DARK_ENABLED", intent="human_dark", approval_ref="David said ok in chat"))
        self.assertIn("NEW_DARK_ENABLED: approval_ref must be event:ev-", self.errors())
        self.rows[-1].pop("approval_ref")
        self.save()
        self.assertIn("NEW_DARK_ENABLED: intent human_dark requires approval_ref", self.errors())
        self.rows[-1].update(intent="agent_safety", approval_ref="R-20261218-01")
        self.save()
        self.assertIn("NEW_DARK_ENABLED: intent must be one of", self.errors())
        self.rows[-1].update(intent="human_dark", review_by="2026-12-17", ramp=ramp_plan(done_by="2026-12-17"))
        self.save()
        self.assertIn("NEW_DARK_ENABLED: intent review_by/expires_at 2026-12-17 is in the past", self.errors())

    def merge_lapsed_rows(self, **overrides: object) -> None:
        """Merge an intent row and a rollout row whose deadlines passed yesterday."""
        lapsed = {"review_by": "2026-12-17", "created": "2026-12-01"}
        self.rows = self.rows[:1] + [
            admitted("DARK_ENABLED", intent="human_dark", approval_ref="R-20261218-01",
                     ramp=ramp_plan(done_by="2026-12-17"), **lapsed, **overrides),
            admitted("NEW_ROUTE_ENABLED", ramp=activation_ramp(done_by="2026-12-17"), **lapsed),
        ]
        self.reads = [row["key"] for row in self.rows]
        self.save()
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)

    def touch_lapsed_rows(self, **changes: object) -> str:
        for row in self.rows[1:]:
            row.update(changes)
        self.save()
        return self.errors()

    def test_valid_extension_renews_a_touched_intent_or_rollout_row(self) -> None:
        self.merge_lapsed_rows(expires_at="2026-12-18")
        errors = self.touch_lapsed_rows(summary="Touched without an extension")
        self.assertIn("DARK_ENABLED: intent review_by/expires_at 2026-12-17 is in the past", errors)
        self.assertIn("NEW_ROUTE_ENABLED: ramp.done_by 2026-12-17 is in the past", errors)
        # The extension's last day still counts.
        for grant in (extension(granted="2026-12-18", until="2026-12-24"),
                      extension(granted="2026-12-10", until="2026-12-18")):
            with self.subTest(grant=grant):
                self.assertEqual("", self.touch_lapsed_rows(extension=grant))
                self.assertEqual("", self.fast_errors("config/feature-flags.yaml"))

    def test_expired_or_invalid_extension_renews_nothing(self) -> None:
        self.merge_lapsed_rows()
        past = ("DARK_ENABLED: intent review_by/expires_at 2026-12-17 is in the past",
                "NEW_ROUTE_ENABLED: ramp.done_by 2026-12-17 is in the past")
        for schema_error, grant in (
            (None, extension(granted="2026-12-10", until="2026-12-17")),
            ("extension.until must be 0 to 14 days", extension(granted="2026-12-18", until="2027-01-15")),
            ("extension.granted must not be in the future", extension(granted="2026-12-19", until="2026-12-24")),
            ("extension.reason must be", extension(granted="2026-12-18", until="2026-12-24", reason="later")),
            ("extension.by must name", extension(granted="2026-12-18", until="2026-12-24", by=" ")),
        ):
            with self.subTest(grant=grant):
                # A malformed extension already stops the full check; an expired one reaches the date rule.
                errors = self.touch_lapsed_rows(extension=grant)
                for expected in past if schema_error is None else (schema_error,):
                    self.assertIn(expected, errors)
                # The admission gate itself also refuses to count it.
                admission = "\n".join(
                    admission_errors({"flags": self.rows}, self.baseline, base_flags={}, as_of=ADMISSION_DAY)
                )
                for expected in past:
                    self.assertIn(expected, admission)

    def test_extension_never_moves_expires_at(self) -> None:
        self.merge_lapsed_rows(expires_at="2026-12-17")
        errors = self.touch_lapsed_rows(extension=extension(granted="2026-12-18", until="2026-12-24"))
        self.assertIn("DARK_ENABLED: intent review_by/expires_at 2026-12-17 is in the past", errors)
        self.assertNotIn("NEW_ROUTE_ENABLED", errors)

    def test_experiment_intent_row_cannot_replace_its_lapsed_extension(self) -> None:
        first = extension(granted="2026-12-03", until="2026-12-17")
        row = admitted("DARK_ENABLED", lifecycle="experiment", intent="experiment", approval_ref="R-20261218-01",
                       created="2026-12-01", review_by="2026-12-03", extension=first, prereg="docs/prereg.md")
        self.write("docs/prereg.md", "# readout\n")
        row.pop("ramp")
        row.pop("auto_action")
        self.rows.append(row)
        self.reads.append("DARK_ENABLED")
        self.save()
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.assertEqual("", self.errors())
        refused = "DARK_ENABLED: second extension refused: ramp or retire"
        second = extension(granted="2026-12-18", until="2027-01-01")
        self.assertEqual(refused, self.touch_lapsed_rows(extension=second))
        # Moving only the grant date is a new grant too, and settling the row does not buy one.
        self.assertIn(refused, self.touch_lapsed_rows(extension=dict(first, granted="2026-12-04")))
        self.assertIn(refused, self.touch_lapsed_rows(extension=second, decision="kill", terminal="off"))
        # Removing it would let a later PR add a fresh one; only a settled row may drop it.
        row.pop("extension")
        self.assertNotIn(refused, self.touch_lapsed_rows())
        self.assertIn(refused, self.touch_lapsed_rows(decision="pending", terminal="on"))

    # --- legitimate launches: each must pass ---

    def test_default_on_ops_kill_passes(self) -> None:
        row = flag("NEW_KILL_ENABLED", lifecycle="ops_kill", decision="keep", fail="open", owner="Goal: Margin",
                   created="2026-12-18")
        row.pop("review_by")
        self.assertEqual("", self.add(row))
        self.assertEqual("", self.fast_errors("config/feature-flags.yaml", "backend/service.py"))

    def test_human_intent_cohort_and_dark_launches_pass(self) -> None:
        self.assertEqual("", self.add(
            admitted("NEW_COHORT_ENABLED", intent="cohort_feature", approval_ref="event:ev-5d61e0b08ea2369a30ba"),
            admitted("NEW_COHORT_PR_ENABLED", intent="cohort_feature",
                     approval_ref="https://github.com/BasedHardware/omi/pull/29135"),
            admitted("NEW_HUMAN_DARK_ENABLED", intent="human_dark",
                     approval_ref="event:ev-5d61e0b08ea2369a30ba"),
            admitted("NEW_RULED_ENABLED", intent="human_dark", approval_ref="R-20261218-01"),
            admitted("NEW_RULED_PREFIX_ENABLED", intent="human_dark", approval_ref="ruling:R-20261218-02"),
            admitted("NEW_BETA_ENABLED", intent="cohort_feature", cohort="macOS beta channel, 5% of accounts"),
        ))

    def test_human_dark_rejects_coarse_card_or_pr_ref_on_new_rows_only(self) -> None:
        # Grandfathered untouched human_dark row with a legacy PR URL stays green.
        self.add(admitted("GRANDFATHERED_DARK", intent="human_dark",
                          approval_ref="https://github.com/BasedHardware/omi/pull/29135"))
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.assertEqual("", self.errors())

        # New/touched human_dark rows must cite an individual event:ev-* or (ruling:)R-*.
        for bad_ref in ("anx:card:foo-bar", "https://github.com/BasedHardware/omi/pull/29999"):
            row = admitted("NEW_COARSE_DARK", intent="human_dark", approval_ref=bad_ref)
            self.rows = [r for r in self.rows if r["key"] != "NEW_COARSE_DARK"]
            self.assertIn("intent human_dark requires an individual approval_ref", self.add(row), bad_ref)

        # Bare card: also fails validation.
        self.rows = [r for r in self.rows if r["key"] != "NEW_COARSE_DARK"]
        self.assertIn("approval_ref must be", self.add(admitted("NEW_COARSE_DARK", intent="human_dark", approval_ref="card:foo")))

    def test_executable_rollout_with_canonical_owner_passes(self) -> None:
        self.assertEqual("", self.add(admitted("NEW_ROUTE_ENABLED", owner="Platform", ramp=activation_ramp())))
        percent = activation_ramp(
            initial_percent=5,
            samples='sum(increase(omi_flag_evaluations_total{flag="NEW_PERCENT_ENABLED",outcome="on"}[1h])) > 0',
        )
        del percent["activation"]
        self.assertEqual("", self.add(admitted("NEW_PERCENT_ENABLED", ramp=percent)))
        # Once merged, a lapsed date on an untouched row never turns other branches red.
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        with redirect_stdout(StringIO()):
            errors, _ = check(self.root, check_render=False, as_of=date(2027, 1, 16))
        self.assertNotIn("is in the past", "\n".join(errors))

    def test_admission_baseline_is_shrink_only_and_required_to_stay(self) -> None:
        self.rows[0]["fail"] = "open"
        self.save()
        self.assertIn("fail_closed LEGACY_ENABLED no longer matches the registry; delete it", self.errors())
        self.baseline["fail_closed"].pop("LEGACY_ENABLED")
        self.save()
        self.assertEqual("", self.errors())
        (self.root / ADMISSION_BASELINE_PATH).unlink()
        self.assertIn("removing the admission baseline is forbidden", self.errors())

    def test_seeding_baseline_is_capped_by_the_merge_base_registry(self) -> None:
        (self.root / ADMISSION_BASELINE_PATH).unlink()
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        self.rows.append(dict(AUTO_FOLDER_ROW))
        self.reads.append("OMI_AUTO_FOLDER_ENABLED")
        self.baseline["fail_closed"]["OMI_AUTO_FOLDER_ENABLED"] = "config_switch"
        self.save()
        errors = self.errors()
        self.assertIn("fail_closed growth is forbidden (OMI_AUTO_FOLDER_ENABLED)", errors)
        self.assertNotIn("LEGACY_ENABLED", errors)

    def test_seeding_baseline_cannot_grandfather_a_read_the_same_diff_adds(self) -> None:
        (self.root / ADMISSION_BASELINE_PATH).unlink()
        base = self.commit_fixture()
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base], cwd=self.root, check=True)
        path = "backend-go/cmd/apid/syncupload.go"
        self.write(path, 'package main\nimport "os"\nvar _ = os.Getenv("GO_SEEDED_DARK_ENABLED")\n')
        self.baseline["unregistered_reads"].append("GO_SEEDED_DARK_ENABLED")
        self.save()
        for errors in (self.errors(), self.fast_errors(ADMISSION_BASELINE_PATH, path)):
            self.assertIn("unregistered_reads growth is forbidden (GO_SEEDED_DARK_ENABLED)", errors)
            # The read the merge-base tree already carried is still grandfathered by the seed.
            self.assertNotIn("GO_LEGACY_ENABLED", errors)

    def test_unregistered_go_flag_read_through_a_local_helper_fails(self) -> None:
        gateway = "backend-go/cmd/gatewayd/config.go"
        self.write(gateway, 'package main\nfunc load(get func(string) string) bool {\n'
                            '\treturn get("LLM_GATEWAY_DARK_ENABLED") == "true"\n}\n')
        apid = "backend-go/cmd/apid/syncupload.go"
        self.write(apid, 'package main\nconst (\n\tEnvHomeDark = "HOME_CONST_DARK_ENABLED"\n\tEnvDormant = "DORMANT_CONST_ENABLED"\n)\n'
                         'func on(env func(string) string) bool { _ = env(EnvHomeDark); return env("SYNC_DARK_MODE") == "serve" }\n'
                         'var _ = lookupEnv("FIRESTORE_PROJECT")\nvar _ = envPercent("SYNC_DARK_PERCENT", 0)\n'
                         'var _ = intEnv(lookup, "PUSHD_DARK_PERCENT", 0)\nvar _ = defaultOn(env, "HOME_DARK_ENABLED")\n'
                         'var _ = env["MAP_DARK_MODE"]\n')
        errors = self.errors()
        self.assertIn(f"{gateway}:3: unregistered feature flag: LLM_GATEWAY_DARK_ENABLED", errors)
        self.assertIn(f"{apid}:3: unregistered feature flag: HOME_CONST_DARK_ENABLED", errors)
        self.assertNotIn("DORMANT_CONST_ENABLED", errors)
        self.assertIn(f"{apid}:6: unregistered feature flag: SYNC_DARK_MODE", errors)
        self.assertIn(f"{apid}:8: unregistered feature flag: SYNC_DARK_PERCENT", errors)
        self.assertIn(f"{apid}:9: unregistered feature flag: PUSHD_DARK_PERCENT", errors)
        self.assertIn(f"{apid}:10: unregistered feature flag: HOME_DARK_ENABLED", errors)
        self.assertIn(f"{apid}:11: unregistered feature flag: MAP_DARK_MODE", errors)
        self.assertNotIn("FIRESTORE_PROJECT", errors)
        fast = self.fast_errors(gateway, apid)
        self.assertIn("unregistered feature flag: LLM_GATEWAY_DARK_ENABLED", fast)
        self.assertIn("unregistered feature flag: HOME_CONST_DARK_ENABLED", fast)
        self.assertNotIn("DORMANT_CONST_ENABLED", fast)
        self.assertIn("unregistered feature flag: SYNC_DARK_MODE", fast)
        self.assertIn("unregistered feature flag: PUSHD_DARK_PERCENT", fast)
        self.assertIn("unregistered feature flag: HOME_DARK_ENABLED", fast)
        self.assertIn("unregistered feature flag: MAP_DARK_MODE", fast)

    def test_generic_or_unrelated_ramp_samples_fail_and_exact_flag_series_passes(self) -> None:
        for samples in (
            "sum(up)",
            'sum(rate(http_requests_total{job="backend"}[5m]))',
            "sum(rate(omi_http_requests_total[5m])) > 0",
            'sum(increase(omi_flag_evaluations_total{flag="OTHER_ENABLED",outcome="on"}[1h]))',
            'sum(increase(omi_flag_evaluations_total{flag=~".*",outcome="on"}[1h]))',
            'sum(up{flag="NEW_ROUTE_ENABLED"}) or sum(omi_flag_evaluations_total{flag="OTHER_ENABLED"})',
            'sum(up{flag="NEW_ROUTE_ENABLED"}) + sum(omi_flag_evaluations_total{flag="OTHER_ENABLED"})',
            'sum(up) + (sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="on"}[1h])) * 0)',
            'sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="on"}[1h])) * 0',
            'sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="off"}[1h]))',
            'sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="on",nonexistent="x"}[1h]))',
            'sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="on"}[0s]))',
            'sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="on"}[1h])) >= 0',
            'sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED"}[1h]))',
            'sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="on"}[1h])) or vector(1)',
        ):
            self.rows = self.rows[:1]
            errors = self.add(admitted("NEW_ROUTE_ENABLED", ramp=activation_ramp(samples=samples)))
            self.assertIn("ramp.samples must be a PromQL query that reads the activated path", errors, samples)
            self.assertIn("ramp.samples must be a PromQL query", self.fast_errors("config/feature-flags.yaml"))
        self.rows = self.rows[:1]
        self.assertEqual(
            "",
            self.add(
                admitted(
                    "NEW_ROUTE_ENABLED",
                    ramp=activation_ramp(
                        samples='sum(increase(omi_flag_evaluations_total{flag="NEW_ROUTE_ENABLED",outcome="on"}[1h]))'
                    ),
                )
            ),
        )


class StructuralFenceTests(unittest.TestCase):
    def test_expired_rows(self):
        row = {"key": "OLD", "review_by": "2026-12-18"}
        extended = {"key": "EXT", "review_by": "2026-11-30", "extension": {"until": "2026-12-31"}}
        expired_ext = {"key": "EXT_PAST", "review_by": "2026-11-30", "extension": {"until": "2026-12-19"}}
        for before, after, fail in [
            ([], [row], True),
            ([row], [dict(row, owner="new")], True),
            ([row], [row], False),
            ([row], [], False),
            ([], [{"key": "NEW", "delete_after": "2026-12-19"}], True),
            ([], [dict(row, review_by="2026-12-20")], False),
            ([extended], [dict(extended, owner="new")], False),
            ([], [expired_ext], True),
        ]:
            errors = []
            check_expiry({"flags": before}, {"flags": after}, date(2026, 12, 20), errors)
            self.assertEqual(bool(errors), fail, after)
            if fail:
                self.assertIn("config/feature-flags.yaml", errors[0])
                self.assertIn("+d", errors[0])
        # Active ruling extends review_by; expired ruling still fails.
        ruling_row = {"key": "LIVE_PRIVACY_LEASE", "review_by": "2026-12-10"}
        errors = []
        check_expiry(
            {"flags": [ruling_row]},
            {"flags": [dict(ruling_row, owner="new")]},
            date(2026, 12, 21),
            errors,
            rulings={"LIVE_PRIVACY_LEASE": ("R-20261210-01", date(2026, 12, 24))},
        )
        self.assertEqual(errors, [])
        check_expiry(
            {"flags": [ruling_row]},
            {"flags": [dict(ruling_row, owner="new")]},
            date(2026, 12, 26),
            errors,
            rulings={"LIVE_PRIVACY_LEASE": ("R-20261210-01", date(2026, 12, 24))},
        )
        self.assertTrue(errors)
        self.assertIn("LIVE_PRIVACY_LEASE", errors[0])

    def test_untouched_calendar_rollover_does_not_break_unrelated_prs(self):
        rows = {"flags": [{"key": str(i), "review_by": "2026-12-21"} for i in range(205)]}
        errors = []
        check_expiry(rows, rows, date(2026, 12, 22), errors)
        self.assertEqual(errors, [])
        # Adding one expired row on top of grandfathered debt still fails.
        after = {"flags": [*rows["flags"], {"key": "NEW_EXPIRED", "review_by": "2026-12-21"}]}
        check_expiry(rows, after, date(2026, 12, 22), errors)
        self.assertTrue(errors)
        self.assertIn("NEW_EXPIRED", errors[0])

    def test_only_new_rollouts_require_deadline_action(self):
        legacy = {"key": "OLD", "lifecycle": "rollout"}
        base = {"flags": [legacy]}
        rows = [{**legacy, "owner": "new owner"}, {"key": "KILL", "lifecycle": "ops_kill"}]
        for action in (None, "hold", "advance", "revert", "retire"):
            with self.subTest(action=action):
                new = {"key": "NEW", "lifecycle": "rollout"}
                if action is not None:
                    new["auto_action"] = action
                errors = []
                check_expiry(base, {"flags": [*rows, new]}, date(2026, 12, 21), errors)
                if action in (None, "hold"):
                    self.assertEqual(len(errors), 1)
                    self.assertIn("NEW: new rollout needs auto_action", errors[0])
                else:
                    self.assertEqual(errors, [])

    def test_settlement_matches_python_kill_switch(self):
        root = Path(__file__).resolve().parents[1]
        for value in ("1", "TRUE", "On", "yes", " true", "on "):
            env = {
                "GO_BATCH_RECORD_WAL_ROUTE": {"value": "on"},
                "GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED": {"value": value},
            }
            overlay = {"overlay": {"cloud_run": {"services": {"backend-sync": {"env": env}}}}}
            with self.subTest(value=value), mock.patch.object(Path, "read_text", return_value=json.dumps(overlay)):
                errors = []
                check_record_route(root, errors)
                self.assertEqual(bool(errors), value in ("yes", " true", "on "))

    def test_wal_route_requires_external_settlement(self):
        root = Path(__file__).resolve().parents[1]
        errors = []
        check_record_route(root, errors)
        self.assertEqual(errors, [])
        # Before #29401 the route was on and the default-off settlement binding absent.
        with mock.patch.object(Path, "read_text", return_value="""
overlay:
  cloud_run:
    services:
      backend-sync:
        env:
          GO_BATCH_RECORD_WAL_ROUTE: {value: 'on'}
"""):
            check_record_route(root, errors)
        self.assertIn("backend-sync must enable", errors[0])


if __name__ == "__main__":
    unittest.main()
