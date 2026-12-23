#!/usr/bin/env python3
"""Contract tests for stale-main auto-deploy exits and downstream step gates."""

import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[2]
DISPATCH = ".github/workflows/gcp_day3_reengagement_email_job.yml"
WORKFLOWS = (
    DISPATCH,
    ".github/workflows/gcp_day3_reengagement_email_job_auto_dev.yml",
)


def test_every_superseded_branch_is_neutral_and_gates_later_steps():
    branch_count = 0
    for relative_path in WORKFLOWS:
        path = ROOT / relative_path
        workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        jobs = workflow["jobs"]
        assert len(jobs) == 1, relative_path
        steps = next(iter(jobs.values()))["steps"]
        prior_checks = []
        for index, step in enumerate(steps):
            condition = step.get("if", "")
            for check_id in prior_checks:
                assert f"steps.{check_id}.outputs.superseded != 'true'" in condition, (
                    relative_path,
                    step.get("name"),
                    check_id,
                )

            run = step.get("run", "")
            if "superseded=true" not in run:
                continue
            branch_count += 1
            check_id = step.get("id")
            assert check_id, (relative_path, step.get("name"))
            assert 'echo "superseded=true" >> "$GITHUB_OUTPUT"' in run
            prior_checks.append(check_id)
            if relative_path == DISPATCH:
                assert "::notice title=Superseded::" in run
                continue
            assert "::notice title=Superseded::main advanced to ${" in run
            assert 'a newer run deploys it' in run
            branch = re.search(
                r'if \[\[ "\$(?:current_main_sha|DEPLOY_SHA)" != "\$(?:ADMITTED_SHA|main_sha)" \]\]; then\n'
                r'(.*?)\n\s*fi',
                run,
                flags=re.DOTALL,
            )
            assert branch is not None, (relative_path, step.get("name"))
            assert "exit 0" in branch.group(1)
            assert "exit 1" not in branch.group(1)

    assert branch_count == 5


def test_dispatch_rechecks_accept_merged_ancestors():
    workflow = yaml.load((ROOT / DISPATCH).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    steps = {step["name"]: step for step in workflow["jobs"]["deploy"]["steps"]}
    admission = steps["Verify exact admitted main source"]["run"]
    assert 'git merge-base --is-ancestor "$DEPLOY_SHA" "$main_sha"' in admission

    with TemporaryDirectory() as directory:
        # A pre-push hook can export GIT_DIR pointing at the real checkout.
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=directory, env=env, text=True).strip()

        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", ".")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.org")
        commit = ("commit", "--allow-empty", "-qm")
        git(*commit, "admitted")
        admitted = git("rev-parse", "HEAD")
        git(*commit, "new main")
        tip = git("rev-parse", "HEAD")
        unmerged = git("commit-tree", "HEAD^{tree}", "-m", "unmerged")
        rejected = subprocess.run(
            ["bash", "-c", admission],
            cwd=directory,
            env=dict(env, DEPLOY_SHA=unmerged),
            capture_output=True,
            text=True,
        )
        assert rejected.returncode == 1
        assert "not an ancestor of origin/main" in rejected.stderr

        serving = "gcr.io/based-hardware/day3-reengagement-email-job:"
        # (admitted SHA, serving image, expected GITHUB_OUTPUT); "refused" fails the step.
        # Unknown lineage refuses: nothing but a tag naming an ancestor admits.
        cases = (
            (admitted, serving + admitted[:7], ""),
            (tip, serving + admitted[:7], ""),
            (tip, serving + tip[:7], ""),
            (admitted, serving + tip[:7], "refused"),
            (admitted, serving + "latest", "refused"),
            (admitted, serving + "@sha256:" + "0" * 64, "refused"),
            (admitted, serving + "0000000", "refused"),
            (admitted, "", "refused"),
            (tip, "", "refused"),
            (unmerged, serving + admitted[:7], "superseded=true"),
        )
        output = Path(directory) / "output"
        for phase in ("image publication", "Cloud Run deployment"):
            step = steps[f"Recheck admitted main before {phase}"]
            assert step["env"]["SERVING_IMAGE"] == "${{ steps.serving_image.outputs.image }}"
            for sha, serving_image, expected in cases:
                output.write_text("")
                step_env = dict(env, ADMITTED_SHA=sha, SERVING_IMAGE=serving_image,
                                GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=os.devnull)
                result = subprocess.run(["bash", "-c", step["run"]], cwd=directory, env=step_env,
                                        capture_output=True, text=True)
                if expected == "refused":
                    assert result.returncode == 1, (phase, sha, serving_image)
                    assert "::error title=" in result.stderr, (phase, sha)
                    assert output.read_text().strip() == "", (phase, sha)
                    continue
                assert result.returncode == 0, (phase, sha, serving_image, result.stderr)
                assert output.read_text().strip() == expected, (phase, sha, serving_image)

        # The serving-image read fails the run. A stub gcloud pins both directions.
        read_step = steps["Read serving job image"]
        assert read_step["id"] == "serving_image"
        assert "continue-on-error" not in read_step
        assert "gcloud run jobs describe" in read_step["run"]
        assert " apply" not in read_step["run"] and " update" not in read_step["run"]
        stub_dir = Path(directory) / "stub-bin"
        stub_dir.mkdir()
        stub = stub_dir / "gcloud"
        read = read_step["run"].replace("${{ vars.GCP_PROJECT_ID }}", "based-hardware")
        read_env = dict(env, PATH=f"{stub_dir}{os.pathsep}{env['PATH']}", SERVICE="day3-reengagement-email-job",
                        REGION="us-central1", GITHUB_OUTPUT=str(output))
        for describe, code in ((f"echo '{serving}{admitted[:7]}'", 0), ("exit 7", 7), ("echo ''", 1)):
            stub.write_text(f"#!/bin/sh\n{describe}\n")
            stub.chmod(0o755)
            output.write_text("")
            result = subprocess.run(["bash", "-c", read], cwd=directory, env=read_env, capture_output=True, text=True)
            assert result.returncode == code, (describe, result.returncode, result.stderr)
            assert output.read_text().strip() == (f"image={serving}{admitted[:7]}" if code == 0 else ""), describe


if __name__ == "__main__":
    test_every_superseded_branch_is_neutral_and_gates_later_steps()
    test_dispatch_rechecks_accept_merged_ancestors()
    print("superseded auto-deploy workflow contracts passed")
