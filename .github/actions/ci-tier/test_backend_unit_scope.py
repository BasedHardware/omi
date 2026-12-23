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
        self.assertFalse(self.decide([], event="merge_group", group_files=[".github/workflows/new.yml"])[0])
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
        for job_name in ("ci-tier", "backend-unit-shard", "backend-unit-guardrails", "backend-unit-suite"):
            block = re.search(
                rf"(?ms)^  {re.escape(job_name)}:\n(.*?)(?=^  [a-zA-Z0-9_-]+:|\Z)",
                TEXT,
            )
            self.assertIsNotNone(block, job_name)
            self.assertIn(draft_guard, block.group(1))
        self.assertEqual(TEXT.count("needs.ci-tier.outputs.applies == 'true'"), 2)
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
        self.assertIn("(github.event_name == 'pull_request' || github.event_name == 'merge_group') && '0' || '1'", EMULATOR)

    def test_the_group_diff_reads_the_checkout_base_ref_without_a_network_fetch(self):
        # Same root cause as the emulator pull-request diff: a full-history
        # checkout already has every branch head, so the redundant live fetch
        # is only a network failure surface during a github.com outage.
        self.assertNotIn("git fetch", self.SCRIPT.read_text(encoding="utf-8"))


class EmulatorWorkflow(unittest.TestCase):
    """The proof check reports on every pull request instead of going absent."""

    def test_the_scope_step_gates_the_proofs_and_keeps_the_check_reporting(self):
        self.assertIn("\n      - id: scope\n", EMULATOR)
        # The scope job decides once; proof shards start only where it applies.
        self.assertIn("applies: ${{ steps.scope.outputs.applies }}", EMULATOR)
        self.assertIn("needs.scope.outputs.applies != 'false'", EMULATOR)
        self.assertIn("steps.pr-diff.outputs.changed_files_file", EMULATOR)
        self.assertIn("--paths-preset emulator-proofs", EMULATOR)
        self.assertNotIn("steps.merge-group-scope", EMULATOR)      # one decision for both events

    def test_token_permissions_stay_read_only(self):
        permissions = EMULATOR[EMULATOR.index("\npermissions:"):EMULATOR.index("\nenv:")]
        self.assertEqual(permissions.strip(), "permissions:\n  contents: read")

    def test_no_pull_request_target_and_no_manual_dispatch(self):
        self.assertNotIn("pull_request_target", EMULATOR)
        self.assertNotIn("workflow_dispatch", EMULATOR[EMULATOR.index("\non:"):EMULATOR.index("\nconcurrency:")])

    def test_pull_request_diff_reads_the_checkout_base_ref_without_a_network_fetch(self):
        """Run 50423874951 attempt 1: a redundant base fetch timed out the scope job.

        The pull_request checkout already fetched every branch head at
        fetch-depth 0, so re-fetching origin/$BASE_REF in the diff step added
        a network call that a transient github.com egress outage turned into
        a five-minute step timeout on a clean commit; attempt 2 of the same
        commit passed. Run the real step with an unreachable origin and require
        it to read the changed paths from the checkout's local base ref.
        """
        document = yaml.safe_load(EMULATOR)
        steps = document["jobs"]["scope"]["steps"]
        checkout = next(step for step in steps if step.get("id") == "checkout")
        self.assertIn("'0'", str(checkout["with"]["fetch-depth"]))
        pr_diff = next(step for step in steps if step.get("id") == "pr-diff")
        script = pr_diff["run"]
        self.assertNotIn("git fetch", script)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "repo"
            repo.mkdir()
            local_vars = subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True).split()
            env = {key: value for key, value in os.environ.items() if key not in [*local_vars, "GIT_NAMESPACE"]}
            env["GIT_CONFIG_NOSYSTEM"] = "1"

            def git(*argv):
                done = subprocess.run(["git", "-C", str(repo), *argv], env=env,
                                      capture_output=True, text=True, check=True)
                return done.stdout.strip()

            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env=env)
            git("config", "user.name", "Workflow test")
            git("config", "user.email", "workflow-test@example.invalid")
            git("config", "core.hooksPath", "/nonexistent-omi-test-hooks")
            git("config", "commit.gpgsign", "false")
            (repo / "scripts").mkdir()
            changed_files_helper = repo / "scripts/changed-files"
            changed_files_helper.write_bytes((HERE.parents[2] / "scripts/changed-files").read_bytes())
            changed_files_helper.chmod(0o755)
            (repo / "backend/database").mkdir(parents=True)
            (repo / "backend/database/seed.py").write_text("seed\n", encoding="utf-8")
            (repo / "README.md").write_text("base\n", encoding="utf-8")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", base)
            # Same shape as a full-history checkout: the base branch ref is
            # present locally, while a network fetch would fail immediately.
            git("remote", "add", "origin", "https://127.0.0.1:9/omi.git")
            git("switch", "-qc", "feature")
            (repo / "backend/database/users.py").write_text("changed\n", encoding="utf-8")
            git("add", "--", "backend/database/users.py")
            git("commit", "-qm", "feature")
            head = git("rev-parse", "HEAD")

            output = root / "github-output"
            done = subprocess.run(
                ["bash", "-e", "-c", script],
                cwd=repo,
                env={**env, "BASE_REF": "main", "HEAD_SHA": head,
                     "RUNNER_TEMP": str(root), "GITHUB_OUTPUT": str(output)},
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            declared = next(line.split("=", 1)[1] for line in output.read_text().splitlines()
                            if line.startswith("changed_files_file="))
            self.assertEqual(Path(declared).read_bytes(), b"backend/database/users.py\0")

    def test_the_scope_step_argv_runs_the_cli(self):
        # Run the step's exact argument list: argparse must accept it on every
        # pull_request and merge_group run (a missing required flag exits 2 and
        # fails the required check).
        self.assertIn("--workflow .github/workflows/backend-emulator-proofs.yml", EMULATOR)
        for files, expected in ((["backend/database/users.py"], "true"), (["README.md"], "false")):
            with tempfile.TemporaryDirectory() as temp:
                changed = Path(temp) / "changed.nul"
                changed.write_bytes(b"".join(name.encode() + b"\0" for name in files))
                output = Path(temp) / "output"
                done = subprocess.run(
                    [os.sys.executable, str(HERE / "backend_unit_scope.py"),
                     "--event", "pull_request",
                     "--workflow", str(WORKFLOW.with_name("backend-emulator-proofs.yml")),
                     "--paths-preset", "emulator-proofs",
                     "--merge-group-filter", "pull_request",
                     "--changed-files-file", str(changed)],
                    env=dict(os.environ, GITHUB_OUTPUT=str(output)),
                    capture_output=True, text=True,
                )
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn(f"applies={expected}\n", output.read_text(), files)

    def test_superseded_pull_request_run_leaves_the_gate_skipped(self):
        document = yaml.safe_load(EMULATOR)
        gate = document["jobs"]["emulator-proofs-gate"]
        condition = gate["if"]
        self.assertIn("always()", condition)
        self.assertIn("github.event_name != 'pull_request' || !github.event.pull_request.draft", condition)
        self.assertIn("github.event_name == 'merge_group' || !cancelled()", condition)
        self.assertIn("EVENT_NAME", gate["steps"][0]["env"])

    def test_gate_defers_cancelled_work_only_outside_merge_groups(self):
        document = yaml.safe_load(EMULATOR)
        run = document["jobs"]["emulator-proofs-gate"]["steps"][0]["run"]

        def run_gate(event_name, scope_result, applies, proofs_result):
            return subprocess.run(
                ["bash", "-e", "-c", run],
                env={
                    "PATH": os.environ["PATH"],
                    "EVENT_NAME": event_name,
                    "SCOPE_RESULT": scope_result,
                    "APPLIES": applies,
                    "PROOFS_RESULT": proofs_result,
                },
                capture_output=True,
                text=True,
                check=False,
            )

        for event, scope_result, proofs_result in (
            ("pull_request", "cancelled", "cancelled"),
            ("pull_request", "success", "cancelled"),
            ("workflow_call", "cancelled", "cancelled"),
        ):
            with self.subTest(event=event, scope=scope_result, proofs=proofs_result):
                result = run_gate(event, scope_result, "", proofs_result)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("deferring to that run's gate", result.stdout)

        # A cancelled merge group must still fail closed.
        result = run_gate("merge_group", "cancelled", "", "cancelled")
        self.assertEqual(result.returncode, 1)
        self.assertIn("emulator proof scope job did not succeed: cancelled", result.stdout)

        # Real failures remain failures on pull requests.
        self.assertEqual(run_gate("pull_request", "failure", "", "skipped").returncode, 1)
        self.assertEqual(run_gate("pull_request", "success", "true", "failure").returncode, 1)
        self.assertEqual(run_gate("pull_request", "success", "false", "skipped").returncode, 0)


if __name__ == "__main__":
    unittest.main()
