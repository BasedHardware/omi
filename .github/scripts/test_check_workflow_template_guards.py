"""check_workflow_template_guards: the 2026-11-25 Listen template break must fail; guarded forms must pass."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("guards", HERE / "check_workflow_template_guards.py")
guards = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guards)

INPUTS = """name: fixture
on:
  workflow_dispatch:
    inputs:
      mode:
        required: true
        default: deploy
        type: choice
        options: [deploy, evidence]
      evidence_request:
        required: false
        default: ''
      must:
        required: true
        default: '{}'
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
"""

# The exact expression 2759f0d added (gcp_backend_listen_helm.yml, 11-25), and the guard ad381c64615 put first.
BROKEN = ("${{ fromJSON(inputs.evidence_request).overlay_state != 'references' "
          "&& secrets.LISTEN_PRIVATE_VALUES_YAML || '' }}")
FIXED = ("${{ inputs.mode == 'evidence' && fromJSON(inputs.evidence_request).overlay_state != 'references' "
         "&& secrets.LISTEN_PRIVATE_VALUES_YAML || '' }}")


def findings(step: str) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "wf.yml"
        path.write_text(INPUTS + step)
        return guards.check_file(path)


class TemplateGuardTests(unittest.TestCase):
    def test_the_11_25_listen_expression_fails_and_its_fix_passes(self):
        self.assertEqual(len(findings(f"      - run: x\n        env:\n          V: \"{BROKEN}\"\n")), 1)
        self.assertEqual(findings(f"      - run: x\n        env:\n          V: \"{FIXED}\"\n"), [])

    def test_bare_if_and_with_values_are_checked(self):
        self.assertEqual(len(findings("      - if: fromJSON(inputs.evidence_request).image_only != null\n"
                                      "        run: x\n")), 1)
        self.assertEqual(findings("      - if: inputs.mode == 'evidence' && fromJSON(inputs.evidence_request).image_only != null\n"
                                  "        run: x\n"), [])
        self.assertEqual(len(findings("      - uses: a/b@v1\n        with:\n"
                                      "          x: ${{ fromJSON(github.event.inputs.evidence_request).y }}\n")), 1)

    def test_each_or_alternative_needs_its_own_guard(self):
        expr = "${{ inputs.mode == 'evidence' && fromJSON(inputs.evidence_request).a || fromJSON(inputs.evidence_request).b }}"
        self.assertEqual(len(findings(f"      - run: x\n        env:\n          V: \"{expr}\"\n")), 1)
        nested = "${{ (inputs.mode == 'evidence' && fromJSON(inputs.evidence_request).a) || 'none' }}"
        self.assertEqual(findings(f"      - run: x\n        env:\n          V: \"{nested}\"\n"), [])

    def test_wrapped_arguments_are_checked(self):
        # Luna review on #26954: an input wrapped in `|| ''` or inside format() still parses as ''.
        for expr in ("${{ format('{0}', fromJSON(github.event.inputs.evidence_request || '')) }}",
                     "${{ fromJSON(format('{0}', inputs.evidence_request)).a }}"):
            self.assertEqual(len(findings(f"      - run: x\n        env:\n          V: \"{expr}\"\n")), 1, expr)

    def test_a_required_input_with_a_value_needs_no_guard(self):
        self.assertEqual(findings("      - run: x\n        env:\n          V: ${{ fromJSON(inputs.must).a }}\n"), [])

    def test_the_repository_is_clean(self):
        files = sorted((HERE.parent / "workflows").glob("*.y*ml"))
        self.assertTrue(files)
        self.assertEqual([f for path in files for f in guards.check_file(path)], [])


if __name__ == "__main__":
    unittest.main()
