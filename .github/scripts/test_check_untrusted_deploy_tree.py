"""check_untrusted_deploy_tree: the three W8D shapes must fail; their fixes and the reviewed shapes must pass."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("trees", HERE / "check_untrusted_deploy_tree.py")
trees = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trees)

HEAD = """on: {workflow_dispatch: {}}
jobs:
  deploy:
    permissions: {contents: read, id-token: %s}
    steps:
"""
BRANCH = "      - uses: actions/checkout@v7\n        with: {ref: '${{ github.event.inputs.branch }}'}\n"
PROD_OR_BRANCH = ("      - uses: actions/checkout@v7\n        with:\n          ref: ${{ github.event.inputs.environment == 'prod' "
                  "&& 'main' || github.event.inputs.branch }}\n")
TRUSTED = ("      - uses: actions/checkout@v7\n"
           "        with: {ref: '${{ github.workflow_sha }}', path: .trusted}\n")


def run(script: str, extra: str = "") -> str:
    body = "".join(f"          {line}\n" for line in script.strip("\n").split("\n"))
    return f"      - name: step\n{extra}        run: |\n{body}"


def findings(*steps: str, token: str = "write") -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "wf.yml"
        path.write_text(HEAD % token + "".join(steps))
        return trees.check_file(path).get("deploy", [])


# config_train.yml before the fix: the ancestor check covers prod, the detach covers both.
CONFIG_TRAIN = """
if [[ "$OPS_ENV" == prod ]]; then
  source_sha="$OPS_REF"
  git merge-base --is-ancestor "$source_sha" origin/main
else
  git fetch --no-tags origin "$OPS_REF"
  source_sha="$(git rev-parse --verify "FETCH_HEAD^{commit}")"
fi
git checkout --detach "$source_sha"
"""
OPS = run("python3 backend/scripts/ops_train.py validate")


class UntrustedDeployTreeTests(unittest.TestCase):
    def test_the_config_train_shape_fails_for_nonprod_only(self):
        found = findings("      - uses: actions/checkout@v7\n", run(CONFIG_TRAIN), OPS)
        self.assertEqual(len(found), 1, found)
        self.assertIn(" in nonprod from `git checkout --detach", found[0])

    def test_the_plugins_shape_fails_and_a_trusted_checkout_passes(self):
        smoke = "backend/scripts/runtime_image_contracts.py smoke --image x"
        self.assertEqual(len(findings(BRANCH, run("python3 " + smoke))), 2)
        self.assertEqual(findings(BRANCH, TRUSTED, run("python3 .trusted/" + smoke)), [])
        self.assertEqual(findings(BRANCH, run('python3 "$RUNNER_TEMP/ops_train.py" plan')), [])

    def test_the_gateway_shape_fails_and_an_environment_control_root_passes(self):
        script = "{}backend/scripts/deploy-llm-gateway.sh"
        self.assertEqual(len(findings(PROD_OR_BRANCH, run(script.format("")))), 1)
        root = ("        env:\n          CONTROL: ${{ github.event.inputs.environment == 'prod' && '.' || '%s' }}\n")
        self.assertEqual(findings(PROD_OR_BRANCH, TRUSTED, run(script.format("$CONTROL/"), root % ".trusted")), [])
        self.assertEqual(len(findings(PROD_OR_BRANCH, TRUSTED, run(script.format("$CONTROL/"), root % "."))), 1)

    def test_an_unconditional_ancestor_check_is_review(self):
        detach = 'git merge-base --is-ancestor "$sha" origin/main\ngit checkout --detach "$sha"'
        self.assertEqual(findings(run(detach), OPS), [])
        self.assertEqual(findings(BRANCH, run("if ! git merge-base --is-ancestor HEAD origin/main; then exit 1; fi"), OPS), [])
        for hidden in ('if [[ -n "$CHECK" ]]; then\n  git merge-base --is-ancestor "$sha" origin/main\nfi\n'
                       'git checkout --detach "$sha"',
                       'git checkout --detach "$sha"'):
            self.assertEqual(len(findings(run(hidden), OPS)), 2, hidden)

    def test_a_skippable_step_is_not_review(self):
        check = run("git merge-base --is-ancestor HEAD origin/main", "        if: inputs.verify == 'true'\n")
        self.assertEqual(len(findings(BRANCH, check, OPS)), 2)

    def test_prod_steps_and_branches_do_not_see_a_nonprod_branch(self):
        self.assertEqual(findings(PROD_OR_BRANCH, run("python3 .github/scripts/x.py",
                                                      "        if: inputs.environment == 'prod'\n")), [])
        prod = 'if [[ "$DEPLOY_ENV" == prod ]]; then\n  python3 .github/scripts/x.py\n{}fi'
        self.assertEqual(findings(PROD_OR_BRANCH, run(prod.format(""))), [])
        self.assertEqual(len(findings(PROD_OR_BRANCH, run(prod.format("else\n  bash scripts/y.sh\n")))), 1)

    def test_modules_local_actions_and_working_directories_count(self):
        self.assertEqual(len(findings(BRANCH, "      - uses: ./.github/actions/deployment-summary\n")), 2)
        self.assertEqual(len(findings(BRANCH, run("python3 -m scripts.listen_canary_cloud select",
                                                  "        working-directory: backend\n"))), 2)
        self.assertEqual(findings(BRANCH, run("kubectl run x -- sh -c 'python scripts/smoke-llm-gateway.py'")), [])

    def test_a_job_without_oidc_is_out_of_scope(self):
        self.assertEqual(findings(BRANCH, OPS, token="none"), [])

    def test_the_ledger_excuses_only_nonprod_and_must_shrink(self):
        known = frozenset({("wf.yml", "deploy")})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wf.yml"
            for steps, expected in ((PROD_OR_BRANCH + OPS, None), (BRANCH + OPS, " in prod from "), (OPS, "is clean")):
                path.write_text(HEAD % "write" + steps)
                errors = trees.errors_for(path, known)
                self.assertEqual(len(errors), 0 if expected is None else 1, errors)
                if expected:
                    self.assertIn(expected, errors[0])

    def test_the_repository_is_clean_and_the_fixed_workflows_are_not_in_the_ledger(self):
        workflows = HERE.parent / "workflows"
        files = sorted(workflows.glob("*.y*ml"))
        self.assertTrue(files)
        self.assertEqual([error for path in files for error in trees.errors_for(path)], [])
        for name in ("config_train.yml", "gcp_plugins.yml", "gcp_llm_gateway.yml"):
            self.assertEqual(trees.check_file(workflows / name), {})


if __name__ == "__main__":
    unittest.main()
