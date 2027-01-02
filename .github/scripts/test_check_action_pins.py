"""check_action_pins: a movable action in a privileged job must fail; pinned and read-only jobs must pass."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("pins", HERE / "check_action_pins.py")
pins = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pins)

SHA = "9f7340860df7cdfaba9f643d21e26ff0024a5e77"
OIDC = "permissions: {contents: read, id-token: write}"
READ = "permissions: {contents: read}"


def findings(job: str, top: str = "", action: str | None = None) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        workflow = root / ".github/workflows/wf.yml"
        workflow.parent.mkdir(parents=True)
        workflow.write_text(f"{top}\njobs:\n  j:\n" + "".join(f"    {line}\n" for line in job.split("\n")))
        if action is not None:
            path = root / ".github/actions/side/action.yml"
            path.parent.mkdir(parents=True)
            path.write_text(f"runs:\n  using: composite\n  steps:\n    - uses: {action}\n")
        return pins.check_file(workflow, root)


def steps(uses: str, extra: str = "") -> str:
    return f"steps:\n  - uses: {uses}\n{extra}".rstrip()


class ActionPinTests(unittest.TestCase):
    def test_a_tag_in_an_oidc_job_fails_and_a_sha_passes(self):
        self.assertEqual(len(findings(f"{OIDC}\n" + steps("google-github-actions/auth@v3"))), 1)
        self.assertEqual(findings(f"{OIDC}\n" + steps(f"google-github-actions/auth@{SHA} # v3")), [])
        for movable in ("pypa/gh-action-pypi-publish@release/v1", f"a/b@{SHA[:12]}", "a/b"):
            self.assertEqual(len(findings(f"{OIDC}\n" + steps(movable))), 1, movable)

    def test_every_kind_of_privilege_counts(self):
        uses = steps("actions/checkout@v7")
        self.assertEqual(len(findings(f"permissions: {{contents: write}}\n{uses}")), 1)
        self.assertEqual(len(findings(uses, top="permissions: write-all")), 1)
        self.assertEqual(len(findings(uses, top="permissions: {issues: write}")), 1)
        self.assertEqual(len(findings(uses, top=f"{READ}\nenv: {{T: '${{{{ secrets.T }}}}'}}")), 1)
        self.assertEqual(len(findings(f"{READ}\n" + steps("actions/checkout@v7",
                                                         "  - run: x\n    env: {T: '${{ secrets.T }}'}"))), 1)
        self.assertEqual(len(findings(f"{READ}\nsecrets: inherit\nuses: o/r/.github/workflows/w.yml@main")), 1)

    def test_a_read_only_job_and_its_override_are_not_forced(self):
        uses = steps("actions/checkout@v7")
        self.assertEqual(findings(f"{READ}\n{uses}"), [])
        self.assertEqual(findings(f"{READ}\n{uses}", top="permissions: {contents: write}"), [])

    def test_local_actions_are_followed_including_staged_copies(self):
        for local in ("./.github/actions/side", "./.github/staged/.github/actions/side"):
            self.assertEqual(len(findings(f"{OIDC}\n" + steps(local), action="a/b@v1")), 1, local)
            self.assertEqual(findings(f"{OIDC}\n" + steps(local), action=f"a/b@{SHA}"), [])
        self.assertEqual(findings(f"{READ}\n" + steps("./.github/actions/side"), action="a/b@v1"), [])

    def test_docker_references_need_a_digest_in_privileged_jobs(self):
        digest = "sha256:" + "a" * 64
        for movable in ("docker://alpine:3", f"docker://alpine@{digest[:-1]}", f"docker://alpine:3@{SHA}"):
            self.assertEqual(len(findings(f"{OIDC}\n" + steps(movable))), 1, movable)
            self.assertEqual(len(findings(f"{OIDC}\n" + steps("./.github/actions/side"), action=movable)), 1, movable)
        self.assertEqual(findings(f"{OIDC}\n" + steps(f"docker://alpine:3@{digest}")), [])
        self.assertEqual(findings(f"{READ}\n" + steps("docker://alpine:3")), [])

    def test_the_repository_is_clean(self):
        files = sorted((HERE.parent / "workflows").glob("*.y*ml"))
        self.assertTrue(files)
        self.assertEqual([f for path in files for f in pins.check_file(path)], [])


if __name__ == "__main__":
    unittest.main()
