#!/usr/bin/env python3
"""Offline fixtures for the backend unit suite's pull-request scope decision."""

import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess

import yaml

HERE = Path(__file__).resolve().parent
WORKFLOW = HERE.parents[1] / "workflows" / "backend-unit-tests.yml"
SHARD_PLANNER = HERE.parents[2] / "backend" / "scripts" / "prepare_backend_unit_shards.sh"
SPEC = importlib.util.spec_from_file_location("backend_unit_scope", HERE / "backend_unit_scope.py")
scope = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scope)
TEXT = WORKFLOW.read_text(encoding="utf-8")
EMULATOR = WORKFLOW.with_name("backend-emulator-proofs.yml").read_text(encoding="utf-8")
EMULATOR_PATHS = scope.EMULATOR_PROOF_PATHS


def gh(files, code=0):
    return lambda argv, **kwargs: CompletedProcess(argv, code, "\n".join(files) + ("\n" if files else ""), "boom")


class Scope(unittest.TestCase):
    def decide(self, files, event="pull_request", text=TEXT, pr="7", code=0, group_files=None):
        return scope.decide(event, text, "BasedHardware/omi", pr, gh(files, code), merge_group_files=group_files)

    def test_scope_uses_the_selectors_rules(self):
        for event in ("pull_request", "merge_group"):
            for path, expected in (
                ("app/lib/pages/home/home_deep_links.dart", True),
                ("app/lib/pages/settings/about_page.dart", False),
                ("app/lib/models/announcement.dart", True),
                ("app/lib/models/subscription.dart", True),
                ("app/lib/models/user_usage.dart", True),
                ("backend-go/docs/contracts/testdata/listen-edge-v1/audio_batch/added.json", True),
                ("backend-go/docs/contracts/testdata/listen-edge-v1/sibling/added.json", False),
                ("contracts/note_citation_contract.json", True),
                ("contracts/other/note_citation_contract.json", False),
                ("desktop/macos/Desktop/Sources/Onboarding/OnboardingMemoryLogImportService.swift", True),
                ("desktop/macos/Desktop/Sources/Onboarding/Removed.swift", True),
                ("desktop/macos/Desktop/Sources/Services/APIClient/APIClient+Apps.swift", True),
                ("desktop/windows/src/renderer/src/lib/apiClient.ts", True),
                ("desktop/windows/README.md", False),
                ("backend-go/deploy/workerd/values-prod.yaml", True),
            ):
                with self.subTest(event=event, path=path):
                    applies, reason = self.decide([path], event, group_files=[path])
                    self.assertEqual(applies, expected, reason)
                    if applies and event == "merge_group":
                        self.assertIn("selects backend unit test", reason)

    def test_reads_the_workflows_own_push_paths(self):
        paths = scope.workflow_paths(TEXT, "push")
        self.assertIn("backend/**", paths)
        self.assertIn(".github/workflows/**", paths)
        self.assertGreater(len(paths), 30)
        self.assertNotIn("main", paths)                      # the branches list is not a path
        self.assertTrue(all(not path.startswith(("'", '"')) for path in paths))

    def test_backend_and_workflow_changes_apply(self):
        for name in ("backend/routers/sync.py", "backend/tests/unit/test_x.py", "package.json", "firestore.indexes.json",
                     ".github/workflows/gcp_backend_pusher.yml", ".github/workflows/anything/new.yml",
                     ".github/actions/ci-tier/resolve.sh", "scripts/pre-push", ".gitignore"):
            applies, reason = self.decide(["README.md", name])
            self.assertTrue(applies, name)
            self.assertIn(name, reason)

    def test_changes_the_suite_does_not_cover_do_not_apply(self):
        applies, reason = self.decide(["app/lib/pages/home/page.dart", "desktop/macos/Desktop/Tests/A.swift",
                                       "web/app/src/x.tsx", "docs/readme.md", ".github/scripts/ui-author-approval.cjs",
                                       "backendish/file.py", "scripts/pre-push.bak", "x/package.json"])
        self.assertFalse(applies)
        self.assertIn("none of 8", reason)

    def test_first_party_client_rest_call_sites_apply(self):
        # #27946: an app-only REST call-site edit skipped the suite on its pull
        # request and first ran the Flutter inventory in the merge queue.
        for name in ("app/lib/backend/http/api/payment.dart", "desktop/macos/Desktop/Sources/APIClient.swift",
                     "desktop/windows/src/api/client.ts", "docs/api-reference/app-client-openapi.json"):
            applies, reason = self.decide(["README.md", name])
            self.assertTrue(applies, name)
            self.assertIn(name, reason)

    def test_flutter_backend_client_scope_on_prs_and_merge_groups(self):
        for path, expected in (
            ("app/lib/backend/http/api/x.dart", True),
            ("app/lib/backend/schema/x.dart", True),
            ("app/lib/pages/home/page.dart", False),
            ("app/lib/backendish/x.dart", False),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.decide([path])[0], expected)
                self.assertEqual(self.decide([], event="merge_group", group_files=[path])[0], expected)

    def test_a_rename_out_of_the_suite_still_applies(self):
        # The files query prints previous_filename too, so the old path arrives as its own line.
        self.assertTrue(self.decide(["archive/old.py", "backend/utils/old.py"])[0])

    def test_every_other_event_applies(self):
        for event in ("push", "workflow_dispatch", "workflow_call", "merge_group", ""):
            self.assertTrue(self.decide(["README.md"], event=event)[0], event)

    def test_merge_group_scope_uses_changed_paths_and_cleanly_skips_noops(self):
        self.assertTrue(self.decide([], event="merge_group", group_files=["backend/routers/sync.py"])[0])
        self.assertFalse(self.decide([], event="merge_group", group_files=[".github/ISSUE_TEMPLATE/new.md"])[0])
        # The workflow contracts scan every workflow, so the queue runs them for a new one too.
        self.assertTrue(self.decide([], event="merge_group", group_files=[".github/workflows/new.yml"])[0])
        applies, reason = self.decide([], event="merge_group", group_files=["README.md"])
        self.assertFalse(applies)
        self.assertIn("none of 1", reason)
        applies, reason = self.decide([], event="merge_group", group_files=[])
        self.assertFalse(applies)
        self.assertIn("no changed paths", reason)
        self.assertTrue(self.decide([], event="merge_group", group_files=None)[0])  # missing diff fails closed
        self.assertFalse(self.decide([], event="merge_group", group_files=["README.md"] * scope.FILE_LIMIT)[0])

    def test_emulator_group_uses_existing_paths(self):
        self.assertIsNotNone(EMULATOR_PATHS)
        self.assertIn("backend/testing/replay_harness/**", EMULATOR_PATHS)
        self.assertEqual(scope.PATH_PRESETS["emulator-proofs"], EMULATOR_PATHS)
        for paths, expected in (
            (["firebase.json"], True),
            (["contracts/note_citation_contract.json"], False),
            (["backend/database/users.py", "archive/users.py"], True),
            (["backend/utils/new_module.py"], True),
            (["backend/unrelated/data.txt", "README.md"], False),
            ([], False),
            (None, True),
        ):
            with self.subTest(paths=paths):
                applies, _ = scope.decide("merge_group", EMULATOR, "", "", merge_group_files=paths,
                                          merge_group_filter="pull_request", path_patterns=EMULATOR_PATHS)
                self.assertEqual(applies, expected)

    def test_emulator_pull_request_scope_publishes_the_check_decision(self):
        # The proof workflow has no `paths` trigger, so the pull request scope is
        # decided from the same list the merge group reads.
        self.assertNotIn("paths:", EMULATOR[EMULATOR.index("\n  pull_request:"):EMULATOR.index("\n  merge_group:")])
        for paths, expected in (
            (["backend/database/users.py"], True),
            (["app/lib/pages/home/page.dart", "README.md"], False),
            (["backend/utils/workers/a.py"], True),
        ):
            with self.subTest(paths=paths):
                applies, _ = scope.decide("pull_request", EMULATOR, "BasedHardware/omi", "7",
                                          path_patterns=EMULATOR_PATHS, pull_request_files=paths)
                self.assertEqual(applies, expected)

    def test_an_empty_policy_fails_closed(self):
        applies, reason = scope.decide("pull_request", EMULATOR, "BasedHardware/omi", "7",
                                       path_patterns=(), pull_request_files=["README.md"])
        self.assertTrue(applies)
        self.assertIn("no paths found", reason)

    def test_merge_group_file_reader_preserves_unicode_and_newline_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            changed_files = Path(temp) / "changed.nul"
            changed_files.write_bytes(b"README.md\0backend/tests/unit/caf\xc3\xa9\ncontract.py\0")
            output = Path(temp) / "output"
            env = dict(os.environ, EVENT_NAME="merge_group", CHANGED_FILES_FILE=str(changed_files),
                       GITHUB_OUTPUT=str(output))
            done = subprocess.run(
                [os.sys.executable, str(HERE / "backend_unit_scope.py"), "--workflow", str(WORKFLOW)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(len(output.read_text().splitlines()), 2)
            self.assertIn("applies=true\n", output.read_text())

    def test_merge_group_diff_includes_earlier_queue_entries_and_preserves_special_names(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "repo"
            repo.mkdir()
            env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1")
            subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Workflow test"], check=True, env=env)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "workflow-test@example.invalid"], check=True, env=env)
            (repo / "README.md").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, env=env)
            subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True, env=env)
            base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, env=env, text=True).strip()
            special_name = "backend/tests/unit/caf\u00e9\ncontract.py"
            special_path = repo / special_name
            special_path.parent.mkdir(parents=True)
            special_path.write_text("test\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "--", special_name], check=True, env=env)
            subprocess.run(["git", "-C", str(repo), "commit", "-qm", "special path"], check=True, env=env)
            (repo / "README.md").write_text("later queue entry\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "commit", "-qam", "later queue entry"], check=True, env=env)
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, env=env, text=True).strip()
            done = subprocess.run(
                ["bash", str(WORKFLOW.parents[2] / "scripts" / "changed-files"), "--null", base, head],
                cwd=repo, env=env, capture_output=True, check=True,
            )
            self.assertEqual(done.stdout.split(b"\0"), [b"README.md", special_name.encode(), b""])
            self.assertTrue(self.decide([], event="merge_group", group_files=done.stdout.decode().split("\0")[:-1])[0])

    def test_any_doubt_applies(self):
        self.assertTrue(self.decide(["README.md"], code=1)[0])                      # gh failed
        self.assertTrue(self.decide([])[0])                                         # empty listing
        self.assertTrue(self.decide(["README.md"] * scope.FILE_LIMIT)[0])           # at the API limit
        self.assertTrue(self.decide(["README.md"], pr="")[0])                       # no PR number
        self.assertTrue(self.decide(["README.md"], text="")[0])                     # workflow unreadable
        self.assertTrue(self.decide(["README.md"], text="on:\n  pull_request:\n")[0])  # no push paths

        def boom(*args, **kwargs):
            raise OSError("no gh")
        self.assertTrue(scope.decide("pull_request", TEXT, "o/r", "7", boom)[0])

    def test_glob_translation_matches_github_path_filters(self):
        match = lambda pattern, name: scope.glob_regex(pattern).fullmatch(name) is not None  # noqa: E731
        self.assertTrue(match("backend/**", "backend/a/b/c.py"))
        self.assertFalse(match("backend/**", "backend"))
        self.assertTrue(match(".github/workflows/gcp_backend*.yml", ".github/workflows/gcp_backend_pusher.yml"))
        self.assertFalse(match(".github/workflows/gcp_backend*.yml", ".github/workflows/x/gcp_backend_a.yml"))
        self.assertFalse(match("package.json", "packageXjson"))

    def test_main_writes_the_output_and_never_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "out"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), EVENT_NAME="push", PATH=os.environ["PATH"])
            done = subprocess.run(["python3", str(HERE / "backend_unit_scope.py"), "--workflow", str(WORKFLOW)],
                                  env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(len(output.read_text().splitlines()), 2)
            self.assertIn("applies=true\n", output.read_text())
            output.unlink()
            env.update(EVENT_NAME="pull_request", REPO="o/r", PR_NUMBER="1", PATH=temp)   # no gh on PATH
            done = subprocess.run([os.sys.executable, str(HERE / "backend_unit_scope.py"), "--workflow", "/nonexistent"],
                                  env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(len(output.read_text().splitlines()), 2)
            self.assertIn("applies=true\n", output.read_text())


class Workflow(unittest.TestCase):
    """The workflow wiring that makes the check always report and never skip in doubt."""

    def test_every_pull_request_starts_the_workflow(self):
        block = TEXT[TEXT.index("\n  pull_request:"):TEXT.index("\n  workflow_dispatch:")]
        self.assertNotIn("paths", block.replace("push paths", ""))

    def test_merge_group_trigger_full_ci_and_base_diff_are_pinned(self):
        block = TEXT[TEXT.index("\n  merge_group:"):TEXT.index("\n  workflow_dispatch:")]
        self.assertIn("types: [checks_requested]", block)
        self.assertIn("github.event_name == 'merge_group' && steps.unit-plan.outputs.group_full_ci", TEXT)
        self.assertIn("MERGE_GROUP_BASE_SHA: ${{ github.event.merge_group.base_sha }}", TEXT)
        self.assertIn("MERGE_GROUP_HEAD_SHA: ${{ github.event.merge_group.head_sha }}", TEXT)
        self.assertIn('merge_group_changed_files.sh "$RUNNER_TEMP/backend-unit-merge-group-files.nul"', TEXT)
        self.assertIn("UNIT_GROUP_BASE:", TEXT)
        self.assertIn("UNIT_GROUP_HEAD:", TEXT)
        planner = SHARD_PLANNER.read_text(encoding="utf-8")
        self.assertNotIn("FULL_CI", planner)
        self.assertIn('scripts/changed-files "$base" "$head"', planner)
        self.assertIn('git rev-parse HEAD', planner)

    def test_a_main_push_plans_its_shards_over_the_rotation_each_shard_runs(self):
        planner = SHARD_PLANNER.read_text(encoding="utf-8")
        main = planner[planner.index("\n  main)"):planner.index("\n  all)")]
        self.assertIn('--rotation "${UNIT_ROTATION:?', main)
        self.assertIn('plan_shards "$selected_tests" true', main)
        self.assertIn("UNIT_ROTATION: ${{ steps.unit-plan.outputs.rotation }}", TEXT)
        self.assertIn('BACKEND_UNIT_FORCE_TYPECHECK=1 bash scripts/run-unit-ci.sh '
                      '--changed-files "$UNIT_CHANGED_FILES" --rotation "$UNIT_ROTATION"', TEXT)

    def test_the_scope_step_may_read_pull_request_files(self):
        permissions = TEXT[TEXT.index("\npermissions:"):TEXT.index("\nconcurrency:")]
        self.assertIn("  pull-requests: read\n", permissions)

    def test_scope_output_defaults_to_applies_and_nightly_always_applies(self):
        self.assertIn("applies: ${{ inputs.nightly_main_sha != '' && 'true' || (steps.scope.outputs.applies || 'true') }}",
                      TEXT)

    def test_heavy_jobs_run_only_in_scope_and_the_gate_still_requires_them(self):
        pull_request = TEXT[TEXT.index("\n  pull_request:"):TEXT.index("\n  workflow_dispatch:")]
        self.assertIn("ready_for_review", pull_request)
        draft_guard = "github.event_name != 'pull_request' || !github.event.pull_request.draft"
        for job_name in ("ci-tier", "backend-unit-shard-pr", "backend-unit-suite"):
            block = re.search(
                rf"(?ms)^  {re.escape(job_name)}:\n(.*?)(?=^  [a-zA-Z0-9_-]+:|\Z)",
                TEXT,
            )
            self.assertIsNotNone(block, job_name)
            self.assertIn(draft_guard, block.group(1))
        self.assertEqual(TEXT.count("needs.ci-tier.outputs.applies == 'true'"), 4)
        gate = TEXT[TEXT.index("  backend-unit-suite:"):]
        self.assertIn("always() && !cancelled()", gate)
        self.assertIn('[ "$TIER_RESULT" = "success" ] && [ "$APPLIES" = "false" ]', gate)
        self.assertIn('[ "$SHARD_RESULT" != "skipped" ] || [ "$GUARDRAILS_RESULT" != "skipped" ]', gate)
        # The in-scope path is unchanged: shards must succeed.
        self.assertIn('if [ "$SHARD_RESULT" != "success" ]; then', gate)



class MergeGroupDiff(unittest.TestCase):
    """A queue commit is scoped by everything it adds to the base branch."""

    SCRIPT = HERE / "merge_group_changed_files.sh"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1")
        self.origin, self.repo = root / "origin.git", root / "repo"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True, env=self.env)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True, env=self.env)
        self.git("config", "user.name", "Workflow test")
        self.git("config", "user.email", "workflow-test@example.invalid")
        self.git("remote", "add", "origin", str(self.origin))
        (self.repo / "scripts").mkdir()
        changed_files = self.repo / "scripts" / "changed-files"
        changed_files.write_bytes((HERE.parents[2] / "scripts" / "changed-files").read_bytes())
        changed_files.chmod(0o755)
        self.main = self.commit("scripts/changed-files")
        self.git("push", "-q", "origin", "main")
        # The queue builds each entry on the one ahead of it.
        (self.repo / "backend").mkdir()
        self.backend_entry = self.commit("backend/main.py")
        self.docs_entry = self.commit("README.md")

    def git(self, *argv):
        done = subprocess.run(["git", "-C", str(self.repo), *argv], check=True, env=self.env,
                              capture_output=True, text=True)
        return done.stdout.strip()

    def commit(self, path):
        if not (self.repo / path).exists():
            (self.repo / path).write_text("x\n", encoding="utf-8")
        self.git("add", "--", path)
        self.git("commit", "-qm", path)
        return self.git("rev-parse", "HEAD")

    def group_paths(self, head, base_ref="refs/heads/main"):
        out = Path(self.tmp.name) / "paths.nul"
        done = subprocess.run(["bash", str(self.SCRIPT), str(out)], cwd=self.repo, capture_output=True, text=True,
                              env=dict(self.env, MERGE_GROUP_BASE_REF=base_ref, MERGE_GROUP_HEAD_SHA=head))
        if done.returncode:
            return None
        return [os.fsdecode(path) for path in out.read_bytes().split(b"\0") if path]

    def test_a_docs_entry_behind_an_unmerged_backend_entry_is_scoped_by_both(self):
        # merge_group.base_sha is backend_entry here, so base_sha..head_sha lists README.md only.
        self.assertEqual(self.git("diff", "--name-only", self.backend_entry, self.docs_entry), "README.md")
        paths = self.group_paths(self.docs_entry)
        self.assertEqual(sorted(paths), ["README.md", "backend/main.py"])
        self.assertTrue(scope.decide("merge_group", TEXT, "", "", merge_group_files=paths)[0])

    def test_entries_already_on_the_base_branch_are_not_counted_again(self):
        self.git("push", "-q", "origin", f"{self.backend_entry}:refs/heads/main")
        paths = self.group_paths(self.docs_entry)
        self.assertEqual(paths, ["README.md"])
        self.assertFalse(scope.decide("merge_group", TEXT, "", "", merge_group_files=paths)[0])

    def test_an_unreadable_group_fails_instead_of_skipping(self):
        self.assertIsNone(self.group_paths("not-a-sha"))
        self.assertIsNone(self.group_paths(self.backend_entry))               # checkout is not the group head
        self.assertIsNone(self.group_paths(self.docs_entry, base_ref=""))
        self.assertIsNone(self.group_paths(self.docs_entry, base_ref="refs/heads/missing"))

    def test_both_required_checks_and_go_checks_read_the_group_diff(self):
        go = WORKFLOW.with_name("backend-go-checks.yml").read_text(encoding="utf-8")
        for text in (TEXT, EMULATOR, go):
            self.assertIn("merge_group_changed_files.sh", text)
            self.assertNotIn('changed-files --null "$MERGE_GROUP_BASE_SHA"', text)
        self.assertIn("\n  merge_group:\n    types: [checks_requested]\n", go)
        self.assertIn("github.event_name == 'merge_group' && '0' || '1'", EMULATOR)

    def test_the_group_diff_reads_the_checkout_base_ref_without_a_network_fetch(self):
        # Same root cause as the emulator pull-request diff: a full-history
        # checkout already has every branch head, so the redundant live fetch
        # is only a network failure surface during a github.com outage.
        self.assertNotIn("git fetch", self.SCRIPT.read_text(encoding="utf-8"))


def emulator_condition(condition, event, applies="", draft=False):
    """Evaluate one of the emulator workflow's job or step conditions."""
    text = str(condition).strip().removeprefix("${{").removesuffix("}}").strip()
    for name, value in (("github.event_name", event), ("needs.scope.outputs.applies", applies),
                        ("steps.checkout.outcome", "success")):
        text = text.replace(name, repr(value))
    text = text.replace("!github.event.pull_request.draft", str(not draft)).replace("always()", "True")
    text = text.replace("!cancelled()", "True")  # these cases describe runs nobody superseded
    text = " ".join(text.replace("&&", " and ").replace("||", " or ").split())
    return bool(eval(text, {"__builtins__": {}}))  # a leftover name raises, so an unknown term fails the test


class EmulatorWorkflow(unittest.TestCase):
    """The proofs run in merge groups and nightly; the check reports on every pull request."""

    JOBS = yaml.safe_load(EMULATOR)["jobs"]

    def steps(self, event):
        return [step for step in self.JOBS["scope"]["steps"]
                if "if" not in step or emulator_condition(step["if"], event)]

    def gate(self, scope, applies, proofs):
        (step,) = self.JOBS["emulator-proofs-gate"]["steps"]
        return subprocess.run(["bash", "-e", "-c", step["run"]], capture_output=True, text=True, env=dict(
            os.environ, SCOPE_RESULT=scope, APPLIES=applies, PROOFS_RESULT=proofs)).returncode

    def test_a_pull_request_reports_success_without_running_the_proofs(self):
        (step,) = self.steps("pull_request")        # no checkout, diff or proof setup
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            subprocess.run(["bash", "-e", "-c", step["run"]], check=True, capture_output=True,
                           env=dict(os.environ, GITHUB_OUTPUT=str(output)))
            self.assertEqual(output.read_text(), "applies=false\n")
        self.assertEqual(self.JOBS["scope"]["outputs"]["applies"],
                         f"${{{{ steps.{step['id']}.outputs.applies || steps.scope.outputs.applies }}}}")
        for applies in ("false", "true", ""):
            self.assertFalse(emulator_condition(self.JOBS["emulator-proofs"]["if"], "pull_request", applies))
        # The required check is a job that runs and passes: not skipped, not absent.
        gate = self.JOBS["emulator-proofs-gate"]
        self.assertEqual(gate["name"], "Backend emulator proofs")
        self.assertEqual(gate["needs"], ["scope", "emulator-proofs"])
        for job in ("scope", "emulator-proofs-gate"):
            self.assertTrue(emulator_condition(self.JOBS[job]["if"], "pull_request"))
        self.assertNotIn("paths", yaml.load(EMULATOR, Loader=yaml.BaseLoader)["on"]["pull_request"])
        self.assertEqual(self.gate("success", "false", "skipped"), 0)

    def test_merge_groups_and_nightly_still_run_the_proofs(self):
        proofs = self.JOBS["emulator-proofs"]
        self.assertEqual([step.get("id") for step in self.steps("merge_group")],
                         ["checkout", "merge-group-diff", "scope"])
        # The scope reads the diff and two scripts; the whole backend tree is not an input.
        self.assertEqual(self.steps("merge_group")[0]["with"]["sparse-checkout"].split(), [".github", "scripts"])
        # The nightly caller is scheduled or dispatched and has no diff: no answer means the proofs apply.
        for event in ("schedule", "workflow_dispatch"):
            self.assertEqual([step.get("id") for step in self.steps(event)], ["checkout"])
        for event in ("merge_group", "schedule", "workflow_dispatch"):
            for applies, runs in (("true", True), ("", True), ("false", False)):
                self.assertEqual(emulator_condition(proofs["if"], event, applies), runs, (event, applies))
            for job in ("scope", "emulator-proofs-gate"):
                self.assertTrue(emulator_condition(self.JOBS[job]["if"], event))
        self.assertIn("ubuntu-slim", self.JOBS["scope"]["runs-on"])
        self.assertIn("vars.EMULATOR_AFFECTED_ONLY || 'on'", EMULATOR)
        self.assertIn("steps.proofs.outputs.selection", EMULATOR)
        self.assertLess(EMULATOR.index("if ! run_deal timing"), EMULATOR.index("for deal in 1 2 3"))
        self.assertIn("steps.merge-group-diff.outputs.changed_files_file", EMULATOR)

    def test_the_gate_fails_closed(self):
        self.assertEqual(self.gate("success", "true", "success"), 0)
        for case in (("failure", "false", "skipped"), ("success", "", "skipped"), ("success", "true", "skipped"),
                     ("success", "true", "failure"), ("success", "true", "cancelled"), ("success", "false", "failure")):
            self.assertNotEqual(self.gate(*case), 0, case)

    def test_token_permissions_stay_read_only(self):
        permissions = EMULATOR[EMULATOR.index("\npermissions:"):EMULATOR.index("\nenv:")]
        self.assertEqual(permissions.strip(), "permissions:\n  contents: read")

    def test_no_pull_request_target_and_no_manual_dispatch(self):
        self.assertNotIn("pull_request_target", EMULATOR)
        self.assertNotIn("workflow_dispatch", EMULATOR[EMULATOR.index("\non:"):EMULATOR.index("\nconcurrency:")])

    def test_group_selection_includes_protected_proofs_and_off_runs_all(self):
        script = self.steps("merge_group")[-1]["run"]
        select = next(step["run"] for step in self.JOBS["emulator-proofs"]["steps"] if step.get("id") == "proofs")
        with tempfile.TemporaryDirectory() as temp:
            changed = Path(temp) / "changed.nul"
            changed.write_bytes(b"README.md\0")
            for switch in ("on", "off"):
                output = Path(temp) / switch
                subprocess.run(["bash", "-ec", script], cwd=WORKFLOW.parents[2], check=True,
                               env=dict(os.environ, GITHUB_OUTPUT=str(output), CHANGED_FILES_FILE=str(changed),
                                        EMULATOR_AFFECTED_ONLY=switch))
                result = output.read_text()
                self.assertIn("applies=true", result)
                if switch == "off":
                    self.assertNotIn("paths=", result)
                    continue
                subprocess.run(["bash", "-ec", select], cwd=WORKFLOW.parents[2], check=True,
                               env=dict(os.environ, GITHUB_OUTPUT=str(output), RUNNER_TEMP=temp,
                                        GROUP_PATHS=result.split("paths=")[1].strip()))
                selection = output.read_text().split("selection=")[1].strip().split(",")
                inventory = subprocess.check_output(
                    ["bash", "backend/scripts/run-emulator-proofs.sh", "--inventory"],
                    cwd=WORKFLOW.parents[2], text=True).splitlines()
                self.assertLess(len(selection), len(inventory))
                for index, line in enumerate(inventory):
                    if line.startswith(("allowance-held recording release", "allowance parking", "v3 builder pass")):
                        self.assertNotIn(str(index), selection, line)
                    if re.search(r"privacy|custod|deletion|erasur|purge|wipe|memory visibility", line, re.I):
                        self.assertIn(str(index), selection, line)

    def test_superseded_pull_request_run_leaves_the_gate_skipped(self):
        document = yaml.safe_load(EMULATOR)
        gate = document["jobs"]["emulator-proofs-gate"]
        condition = gate["if"]
        self.assertIn("always()", condition)
        self.assertIn("github.event_name != 'pull_request' || !github.event.pull_request.draft", condition)
        self.assertIn("github.event_name == 'merge_group' || !cancelled()", condition)

    def test_gate_fails_closed_on_cancelled_scope_or_shards(self):
        document = yaml.safe_load(EMULATOR)
        run = document["jobs"]["emulator-proofs-gate"]["steps"][0]["run"]

        def run_gate(scope_result, applies, proofs_result):
            return subprocess.run(
                ["bash", "-e", "-c", run],
                env={
                    "PATH": os.environ["PATH"],
                    "SCOPE_RESULT": scope_result,
                    "APPLIES": applies,
                    "PROOFS_RESULT": proofs_result,
                },
                capture_output=True,
                text=True,
                check=False,
            )

        # A job killed by its timeout reports `cancelled` without cancelling
        # the run; the gate must not turn that into a green required check.
        for scope_result, proofs_result in (
            ("cancelled", "cancelled"),
            ("success", "cancelled"),
            ("cancelled", "skipped"),
        ):
            with self.subTest(scope=scope_result, proofs=proofs_result):
                result = run_gate(scope_result, "", proofs_result)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

        self.assertEqual(run_gate("failure", "", "skipped").returncode, 1)
        self.assertEqual(run_gate("success", "true", "failure").returncode, 1)
        self.assertEqual(run_gate("success", "false", "skipped").returncode, 0)
        self.assertEqual(run_gate("success", "true", "success").returncode, 0)


if __name__ == "__main__":
    unittest.main()
