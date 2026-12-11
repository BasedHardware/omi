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
# fetch must restore. Both are exercised for every combination.
CASES = (
    ("pull_request", "backend/probe.py", "true"),
    ("pull_request", "docs/probe.md", "false"),
    ("merge_group", "backend/probe.py", "true"),
    ("merge_group", "docs/probe.md", "false"),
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
        # A `.github` tree exists at the base so the scope job's sparse pattern
        # materializes something to check.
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
            "PR_BASE_REF": "main",
            "MERGE_GROUP_BASE_SHA": base,
            "FULL_CI": "true",
            "NIGHTLY_MAIN_SHA": "",
            "GITHUB_OUTPUT": str(output),
        }
        subprocess.run(["bash", "-e", "-c", fetch], cwd=checkout, env=environment, check=True, timeout=15)
        if event == "merge_group":
            self.assertEqual(git(checkout, "rev-parse", "--is-shallow-repository"), "true")
        else:
            self.assertEqual(git(checkout, "rev-parse", "--is-shallow-repository"), "false")
        result = subprocess.run(
            ["bash", "-e", "-c", scope],
            cwd=checkout,
            env=environment | {"PR_BASE_REF": "origin/main"},
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
        )
        self.assertEqual(result.stdout.strip(), expected)
        self.assertIn(f"applies={applies}", output.read_text().splitlines())
        self.assertFalse(git(checkout, "for-each-ref", "--format=%(refname)", "refs/remotes/origin/pr-merge"))


if __name__ == "__main__":
    unittest.main()
