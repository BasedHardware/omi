"""Pin the scope fetch that preserves a merge-group diff from a depth-one clone.

`backend-hermetic-scope-fixtures` used to run this wiring as a backend pytest
node (`backend/test.sh tests/unit/test_listen_pusher_stack_ci_wiring.py::...`).
The manifest is stdlib-and-pyyaml only, and the Repo Checks main-push job
installs exactly that, so on main `a09850cd62d` the job died with
`No module named pytest` before the guard ran: a check that only runs in a lane
that cannot import its runner is a dead check. The subject is the workflow
shell, not the backend, so the contract lives here where every lane that
selects it can run it.

It executes the real `Fetch hermetic scope base history` and `backend` scope
steps from `.github/actions/detect-changes/action.yml` against a depth-one
clone of a PR merge ref, without network, and requires the base-to-merge diff
and both `applies` outcomes.

`Get changed files` is run the same way for a pull request detector, which
checks out only the merge commit and its parents.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ACTION = ROOT / ".github/actions/detect-changes/action.yml"

# The changed path decides `applies`; the event decides how much history the
# fetch must restore. Every combination is exercised, including `push`, because
# the main-push manifest job that runs this guard only ever sees `push`.
CASES = (
    ("pull_request", "backend/probe.py", "true"),
    ("pull_request", "docs/probe.md", "false"),
    ("merge_group", "backend/probe.py", "true"),
    ("merge_group", "docs/probe.md", "false"),
    ("push", "backend/probe.py", "true"),
    ("push", "docs/probe.md", "false"),
)


def git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(cwd), *args], text=True).strip()


class DetectChangesScopeFetchTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Unix shell scope-fetch integration fixture")
    def test_targeted_scope_fetch_preserves_shallow_checkout_diff(self) -> None:
        for event, changed_path, applies in CASES:
            with self.subTest(event=event, changed_path=changed_path):
                with tempfile.TemporaryDirectory() as raw_tmp:
                    self._assert_case(Path(raw_tmp), event, changed_path, applies)

    def _assert_case(self, tmp_path: Path, event: str, changed_path: str, applies: str) -> None:
        source = tmp_path / "source"
        source.mkdir()
        git(source, "init", "-b", "main")
        identity = ("-c", "user.name=Scope Test", "-c", "user.email=scope@example.invalid")
        # A tracked base tree, so the base-to-merge diff has a real base side.
        (source / ".github" / "workflows").mkdir(parents=True)
        (source / ".github" / "workflows" / "probe.yml").write_text("name: probe\n")
        git(source, "add", ".")
        git(source, *identity, "commit", "-m", "base")
        base = git(source, "rev-parse", "HEAD")
        git(source, "checkout", "-b", "pr-merge")
        changed = source / changed_path
        changed.parent.mkdir()
        changed.write_text("probe\n")
        git(source, "add", ".")
        git(source, *identity, "commit", "-m", "change")
        # Model a PR merge ref whose first parent is main, as actions/checkout sees it.
        git(source, "checkout", "-b", "merge", base)
        git(source, *identity, "merge", "--no-ff", "pr-merge", "-m", "merge")
        if event == "merge_group":
            # A later docs-only queue entry stacks on the one under test. The
            # group's scope must still cover the entry ahead of it.
            (source / "later.md").write_text("later\n")
            git(source, "add", ".")
            git(source, *identity, "commit", "-m", "later queue entry")
        checkout = tmp_path / "checkout"
        subprocess.run(
            ["git", "clone", "--no-local", "--depth=1", "--branch=merge", str(source), str(checkout)],
            check=True,
        )
        self.assertEqual(git(checkout, "rev-parse", "--is-shallow-repository"), "true")
        expected = git(source, "diff", "--name-only", f"{base}...HEAD")

        action = yaml.safe_load(ACTION.read_text())
        steps = action["runs"]["steps"]
        fetch = next(step["run"] for step in steps if step.get("name") == "Fetch hermetic scope base history")
        scope = next(step["run"] for step in steps if step.get("id") == "backend")
        output = tmp_path / "output"
        environment = os.environ | {
            "EVENT_NAME": event,
            "PR_BASE_REF": "refs/heads/main" if event == "merge_group" else "main",
            "PUSH_BEFORE": base,
            "FULL_CI": "true",
            "NIGHTLY_MAIN_SHA": "",
            "GITHUB_OUTPUT": str(output),
        }
        subprocess.run(["bash", "-e", "-c", fetch], cwd=checkout, env=environment, check=True, timeout=15)
        self.assertEqual(git(checkout, "rev-parse", "--is-shallow-repository"), "false")
        if event != "push":
            # The fetch must restore the base branch ref itself, not just history: a
            # refspec that fetched another branch would leave this stale.
            self.assertEqual(git(checkout, "rev-parse", "--verify", "refs/remotes/origin/main"), base)
        # Every event's fetch must put the commit the scope step diffs from in
        # the object store; before the fetch a depth-one clone does not have it.
        git(checkout, "cat-file", "-e", f"{base}^{{commit}}")
        result = subprocess.run(
            ["bash", "-e", "-c", scope],
            cwd=checkout,
            env=environment,
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
        )
        self.assertEqual(result.stdout.strip(), expected)
        self.assertIn(f"applies={applies}", output.read_text().splitlines())


class DetectChangesMergeBaseTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Unix shell scope-fetch integration fixture")
    def test_a_two_commit_checkout_lists_what_a_full_clone_lists(self) -> None:
        """#27774: the branch merged a newer main than the base GitHub built its merge commit on.

        A diff from the merge commit's first parent misses `kept.txt`, which
        the branch changed back relative to that newer main (SCA-9202).
        """
        # A checkout recovery fetches every branch into the still-shallow clone.
        for lookup, recovered in (("ok", False), ("failed", False), ("ok", True), ("failed", True)):
            with self.subTest(lookup=lookup, recovered=recovered), tempfile.TemporaryDirectory() as raw_tmp:
                tmp = Path(raw_tmp)
                source, checkout, tools = tmp / "source", tmp / "checkout", tmp / "tools"
                source.mkdir()
                tools.mkdir()
                git(source, "init", "-b", "main")
                git(source, "config", "user.name", "Scope Test")
                git(source, "config", "user.email", "scope@example.invalid")

                def commit(name: str, text: str) -> str:
                    path = source / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
                    path.chmod(0o755)
                    git(source, "add", ".")
                    git(source, "commit", "-m", name)
                    return git(source, "rev-parse", "HEAD")

                commit("scripts/changed-files", (ROOT / "scripts/changed-files").read_text())
                commit("scripts/pre_push_ci_prediction.py", "import sys\nprint('ARGS', *sys.argv[1:])\n")
                old_main = commit("kept.txt", "old\n")
                newer_main = commit("kept.txt", "new\n")
                git(source, "checkout", "-b", "pr")
                commit("kept.txt", "old\n")
                commit("backend/probe.py", "probe\n")
                git(source, "checkout", "-b", "merge", old_main)
                git(source, "merge", "--no-ff", "-X", "theirs", "pr", "-m", "merge")
                expected = ["backend/probe.py", "kept.txt"]
                self.assertEqual(git(source, "diff", "--name-only", "main...merge").split(), expected)
                self.assertEqual(git(source, "diff", "--name-only", "merge^1", "merge").split(), expected[:1])

                subprocess.run(
                    ["git", "clone", "--no-local", "--depth=2", "--branch=merge", str(source), str(checkout)],
                    check=True,
                    capture_output=True,
                )
                if recovered:
                    git(checkout, "fetch", "origin", "+refs/heads/*:refs/remotes/origin/*")
                    self.assertEqual(git(checkout, "rev-parse", "--is-shallow-repository"), "true")
                (tools / "gh").write_text(
                    f'#!/bin/sh\necho "$*" > {tmp}/gh-args\n' + (f"echo {newer_main}\n" if lookup == "ok" else "exit 1\n")
                )
                (tools / "gh").chmod(0o755)
                action = yaml.safe_load(ACTION.read_text())
                step = next(step["run"] for step in action["runs"]["steps"] if step.get("id") == "changed")
                output = tmp / "output"
                result = subprocess.run(
                    ["bash", "-eo", "pipefail", "-c", step.replace("${{ github.event_name }}", "pull_request")],
                    cwd=checkout,
                    env=os.environ
                    | {
                        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
                        "EVENT_NAME": "pull_request",
                        "BASE_REF": "main",
                        "GITHUB_REPOSITORY": "owner/repo",
                        "GITHUB_OUTPUT": str(output),
                    },
                    text=True,
                    capture_output=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([line for line in result.stdout.splitlines() if line in expected], expected)
                head = git(checkout, "rev-parse", "HEAD")
                self.assertIn(f"repos/owner/repo/compare/main...{head}?", (tmp / "gh-args").read_text())
                base = newer_main if lookup == "ok" else "origin/main"
                self.assertIn(f"--base {base} --event pull_request", result.stdout)
                # Later jobs have a full clone and keep diffing against the live base branch.
                self.assertIn("diff_base=origin/main", output.read_text().splitlines())
                shallow = git(checkout, "rev-parse", "--is-shallow-repository")
                self.assertEqual(shallow, "true" if lookup == "ok" else "false")


if __name__ == "__main__":
    unittest.main()
