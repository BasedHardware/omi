"""Pin the retried fetch that puts a check's build inputs in the module cache.

Backend Go Checks run 48674672607 attempt 1 (job 149616495772) failed `make check`
while building the pinned golangci-lint:

    ../../../../go/pkg/mod/github.com/golangci/golangci-lint/v2@v2.15.0/pkg/golinters/
    paralleltest/paralleltest.go:4:2: github.com/kunwardeep/paralleltest@v1.0.16:
    read "https://proxy.golang.org/github.com/kunwardeep/paralleltest/@v/v1.0.16.zip":
    stream error: stream ID 519; INTERNAL_ERROR; received from peer

Attempt 2 of the same commit passed, so the linter source is not the defect. The
go command downloads each missing module once and has no retry of its own, and the
linter's ~250 modules are not in this module's go.sum, so that fetch happens inside
the check on every runner that does not restore a module cache.

This contract keeps the fetch ahead of the checks and retried, and keeps the checks
themselves un-retried: a retried check would run its work more than once and could
report a pass over a real finding.
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MAKEFILE = ROOT / "backend-go/Makefile"
RETRY_SCRIPT = ROOT / "backend-go/scripts/retry-download.sh"

# The retry script's own default bound. The Makefile must not narrow it.
DEFAULT_ATTEMPTS = 3


def _recipe(name: str) -> list[str]:
    """Return the recipe lines of a Makefile target, without their tabs."""
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    start = next(
        index for index, line in enumerate(lines) if re.match(rf"^{name}:", line)
    )
    recipe: list[str] = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        recipe.append(line.strip())
    return recipe


def _prerequisites(name: str) -> list[str]:
    line = next(
        line
        for line in MAKEFILE.read_text(encoding="utf-8").splitlines()
        if re.match(rf"^{name}:", line)
    )
    return line.split(":", 1)[1].split()


def _variable(name: str) -> str:
    match = re.search(
        rf"^{name}\s*[:?]?=\s*(\S.*)$",
        MAKEFILE.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    if match is None:
        raise AssertionError(f"backend-go/Makefile does not set {name}")
    return match.group(1).strip()


class MakefileFetchContractTests(unittest.TestCase):
    def test_check_runs_every_step(self):
        prerequisites = _prerequisites("check")
        for check in ("vet", "lint", "arch", "test"):
            self.assertIn(check, prerequisites, f"check lost the {check} step")

    def test_every_check_fetches_its_inputs_first(self):
        # An edge on `check` alone holds only under serial make: `make -j check`, or
        # any check run on its own, would fetch inside the check with no retry.
        for target in ("vet", "lint", "arch", "test"):
            self.assertIn(
                "deps",
                _prerequisites(target),
                f"`make {target}` must fetch its module graph first",
            )

    def test_only_lint_builds_the_pinned_linter(self):
        for target in ("vet", "arch", "test"):
            self.assertNotIn(
                "linter",
                _prerequisites(target),
                f"{target} must not pay to build the linter",
            )
        self.assertIn(
            "linter",
            _prerequisites("lint"),
            "`make lint` on a cold machine must build the pinned linter first",
        )
        self.assertEqual(
            _variable("RETRY_DOWNLOAD"),
            "./scripts/retry-download.sh",
            "the fetch must run through the retry script",
        )
        deps = "\n".join(_recipe("deps"))
        self.assertIn(
            "$(RETRY_DOWNLOAD) $(GO) mod download",
            deps,
            "deps must fetch the module graph through the retried fetch",
        )
        linter = "\n".join(_recipe("linter"))
        self.assertIn(
            "$(RETRY_DOWNLOAD) $(GO) run $(GOLANGCI_MODULE)",
            linter,
            "the pinned linter is not a dependency of this module, so building it "
            "must run through the retried fetch",
        )

    def test_checks_are_not_retried(self):
        for target in ("vet", "lint", "arch", "test", "check"):
            for line in _recipe(target):
                self.assertNotIn(
                    "$(RETRY_DOWNLOAD)",
                    line,
                    f"{target} must not retry its own work: {line}",
                )
                self.assertNotIn(
                    "retry-download.sh",
                    line,
                    f"{target} must not retry its own work: {line}",
                )


class RetryScriptTests(unittest.TestCase):
    """Drive the script against a command that fails a controlled number of times."""

    def _run(self, command: list[str], **env: str):
        return subprocess.run(
            [str(RETRY_SCRIPT), *command],
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "DOWNLOAD_RETRY_DELAY_SECONDS": "0",
                **env,
            },
            check=False,
        )

    def test_a_transient_failure_is_retried_until_the_fetch_succeeds(self):
        with tempfile.TemporaryDirectory() as directory:
            counter = Path(directory) / "attempts"
            # Fail the first two attempts, succeed on the third: one proxy reset
            # that the go command would have reported as a check failure.
            fetch = [
                sys.executable,
                "-c",
                "import pathlib,sys\n"
                f"p = pathlib.Path({str(counter)!r})\n"
                "n = int(p.read_text()) + 1 if p.exists() else 1\n"
                "p.write_text(str(n))\n"
                "sys.exit(1 if n < 3 else 0)\n",
            ]
            result = self._run(fetch)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(counter.read_text(), "3")
            self.assertIn("attempt 1/3", result.stderr)
            self.assertIn("attempt 2/3", result.stderr)

    def test_a_persistent_failure_keeps_its_status_and_stops_at_the_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            counter = Path(directory) / "attempts"
            failing = [
                sys.executable,
                "-c",
                "import pathlib\n"
                f"p = pathlib.Path({str(counter)!r})\n"
                "p.write_text(str(int(p.read_text()) + 1 if p.exists() else 1))\n"
                "raise SystemExit(3)\n",
            ]
            result = self._run(failing)
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertEqual(
                counter.read_text(),
                str(DEFAULT_ATTEMPTS),
                "the script must stop at its bound instead of retrying forever",
            )
            self.assertIn("failed 3 attempt(s)", result.stderr)

    def test_an_empty_command_is_a_usage_error_not_a_retry(self):
        result = subprocess.run(
            [str(RETRY_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("no command", result.stderr)


if __name__ == "__main__":
    unittest.main()
