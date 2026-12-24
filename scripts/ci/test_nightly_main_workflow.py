"""Fail closed when PR workflows drift outside the unfiltered nightly graph."""

from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"


def jobs(text):
    body = text.split("\njobs:\n", 1)[1]
    chunks = re.split(r"(?m)^  ([\w-]+):\n", body)
    return dict(zip(chunks[1::2], chunks[2::2]))


def steps(job_text):
    body = job_text.split("\n    steps:\n", 1)[1]
    chunks = re.split(r"(?m)^      - ", body)
    return chunks[1:]


RECOVERY_DEADLINE_SECONDS = 480


def shallow_checkout_recovery_gaps(text):
    """Reasons a shallow Web Checks checkout can red a clean commit during an outage."""
    gaps = []
    for job_name, job_text in jobs(text).items():
        job_steps = steps(job_text)
        shallow = any(
            "uses: actions/checkout@" in step and "filter: blob:none" not in step
            for step in job_steps
        )
        if not shallow:
            continue
        ceiling = re.search(r"(?m)^    timeout-minutes: (\d+)$", job_text)
        if not ceiling or int(ceiling.group(1)) < 30:
            gaps.append(f"{job_name} job ceiling cannot admit checkout, recovery and work")
        for index, step in enumerate(job_steps):
            if "uses: actions/checkout@" not in step:
                continue
            where = f"{job_name} checkout"
            if "id: checkout" not in step:
                gaps.append(f"{where} has no id for the recovery to test")
            if "continue-on-error: true" not in step:
                gaps.append(f"{where} aborts the job before the recovery can run")
            if "timeout-minutes: 10" not in step:
                gaps.append(f"{where} lacks the bounded checkout ceiling")
            ref = re.search(r"(?m)^          ref: (.+)$", step)
            recovery = job_steps[index + 1] if index + 1 < len(job_steps) else ""
            if not recovery.startswith("name: Recover checkout after a truncated fetch\n"):
                gaps.append(f"{where} is not followed by a recovery step")
                continue
            if "if: steps.checkout.outcome == 'failure'" not in recovery:
                gaps.append(f"{where} recovery is not gated on the failed checkout")
            if "timeout-minutes: 10" not in recovery:
                gaps.append(f"{where} recovery lacks its bounded step ceiling")
            target = re.search(r"(?m)^          TARGET_SHA: (.+)$", recovery)
            if not ref or not target or target.group(1) != ref.group(1):
                gaps.append(f"{where} recovery fetches a different ref than the checkout")
            for needed, reason in (
                (f"retry_deadline=$(( SECONDS + {RECOVERY_DEADLINE_SECONDS} ))", "has no wall-clock retry deadline"),
                ("remaining=$(( retry_deadline - SECONDS ))", "never enforces the retry deadline in its loop"),
                ("--depth=1", "does not re-fetch at the shallow checkout's own depth"),
                ('git checkout --progress --force "$TARGET_SHA"', "does not re-checkout the target"),
                ("git diff --quiet HEAD --", "drops the tree-completeness gate"),
            ):
                if needed not in recovery:
                    gaps.append(f"{where} recovery {reason}")
            if "--filter=blob:none" in recovery:
                gaps.append(f"{where} shallow recovery uses the blobless filter")
            if not recovery.rstrip().endswith("exit 1"):
                gaps.append(f"{where} recovery does not fail the job when exhausted")
    return gaps


def permissions(text, indentation):
    """Return a permissions mapping, or None when the block is absent."""
    header = " " * indentation + "permissions:"
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line != header:
            continue
        result = {}
        for entry in lines[index + 1:]:
            if not entry.strip() or entry.lstrip().startswith("#"):
                continue
            entry_indent = len(entry) - len(entry.lstrip())
            if entry_indent <= indentation:
                break
            if entry_indent != indentation + 2:
                continue
            match = re.fullmatch(r"([\w-]+): (read|write|none)", entry.strip())
            if match:
                result[match.group(1)] = match.group(2)
        return result
    return None


# Deliberate, reviewed budget changes to nightly-reusable jobs. The default
# contract is that a PR never changes a reusable job's runner or timeout, so
# the nightly graph's cost stays what CI budgets. Record the new value here
# with the PR that changed it; the assertion below then pins the exact value,
# so any later drift still fails until this dict is edited in review.
# P65: PR-triggered schema provisioning is an external writer, not an offline
# test suite. Calling it from the nightly graph would cross the no-writes
# boundary. Its behavioral tests still run via backend-unit-tests.yml.
PR_SCHEMA_WRITERS = {"gcp_firestore_indexes.yml"}
# PR Metadata is event-only: it reads the live PR body and labels on edited,
# labeled, and unlabeled events. The immutable nightly main snapshot has no PR
# body or label context; Repo Checks still covers its code and hygiene lanes.
# Release Eligibility runs on pull requests only to report its required check
# (the job is skipped there); every main push already runs its verdict.
PR_EVENT_ONLY_WORKFLOWS = {"pr-metadata.yml", "release-eligibility.yml"}
NIGHTLY_ONLY_WORKFLOWS = {
    "backend-slow-timing-tests.yml", "backend-checks.yml", "openapi-contract.yml",
    "desktop-backend-contracts.yml", "runtime_image_contracts.yml",
}
# Repo Checks' metadata job moved to the event-only workflow above; it must not
# run from the pinned nightly reusable call that has no PR body or labels.
REMOVED_NIGHTLY_JOBS = {
    "repo-checks.yml": {"metadata-preflight"},
    "backend-hermetic-e2e.yml": {"replay-harness-phase0a-gauntlet"},
}
ADDED_NIGHTLY_JOBS = {
    "repo-checks.yml": {"main-push-manifest"},
    # SCA-9202: the proof job became a scope job, three shards and a slim gate.
    "backend-emulator-proofs.yml": {"scope", "emulator-proofs-gate"},
}

MOBILE_PR_RUNNER = "${{ needs.admit.outputs.priority == 'true' && 'omi-pr-priority-2core' || 'ubuntu-latest' }}"

# 2026-12-10 CI queue: two shell-only gates moved to the one-CPU ubuntu-slim
# label, whose jobs started in 0.9 min (p50) while ubuntu-latest jobs queued 21.
SLIM_RUNNER = "${{ vars.OMI_CI_SLIM_DISABLED == 'true' && 'ubuntu-latest' || 'ubuntu-slim' }}"

# SCA-9202: a merge group's plan runs on ubuntu-latest so a one-shard group can
# finish its guardrails and shard in the same job. 90 minutes is the sum of the
# shard's 55-minute and guardrails' 35-minute hang bounds it stands in for; the
# nightly call stays on slim.
UNIT_TIER_RUNNER = (
    "${{ (vars.OMI_CI_SLIM_DISABLED == 'true' || (github.event_name == 'merge_group' "
    "&& vars.BACKEND_UNIT_MERGE_GROUP_INLINE != 'off')) && 'ubuntu-latest' || 'ubuntu-slim' }}"
)

INTENTIONAL_BUDGET_CHANGES = {
    ("backend-checks.yml", "changes", "runs-on"): SLIM_RUNNER,
    ("backend-hermetic-e2e.yml", "scope", "runs-on"): SLIM_RUNNER,
    ("backend-unit-tests.yml", "ci-tier", "runs-on"): UNIT_TIER_RUNNER,
    # SCA-10761: the shard hang bound rises 35 -> 55 for its bounded checkout
    # and hydration recovery; ci-tier stands in for shard + guardrails (55+35).
    ("backend-unit-tests.yml", "ci-tier", "timeout-minutes"): "90",
    ("backend-unit-tests.yml", "backend-unit-suite", "runs-on"): SLIM_RUNNER,
    ("desktop-checks.yml", "changes", "runs-on"): SLIM_RUNNER,
    ("desktop-swift-ci.yml", "changes", "runs-on"): SLIM_RUNNER,
    ("repo-checks.yml", "changes", "runs-on"): SLIM_RUNNER,
    ("web-checks.yml", "changes", "runs-on"): SLIM_RUNNER,
    ("backend-hermetic-e2e.yml", "merge-gate", "runs-on"): SLIM_RUNNER,
    ("desktop-swift-ci.yml", "desktop-swift", "runs-on"): SLIM_RUNNER,
    ("desktop-swift-ci.yml", "desktop-swift", "timeout-minutes"): "5",
    ("mobile-app-checks.yml", "admit", "runs-on"): "ubuntu-slim",
    # SCA-10315 (FC-blobless-checkout-truncated-hydration): priority
    # admission's sparse blobless checkout now keeps the job alive through a
    # bounded recovery, and its candidate fetch retries inside the step
    # ceiling, so 20 minutes admits checkout, recovery, fetch and diff instead
    # of failing a clean commit during a brief github.com outage.
    ("mobile-app-checks.yml", "admit", "timeout-minutes"): "20",
    # SCA-10317 (FC-checkout-retry-window-shorter-than-outage): the OpenAPI
    # Contract full-history checkout now carries a 10-minute ceiling and a
    # 10-minute recovery step, so the job ceiling must admit both plus the
    # contract checks instead of cancelling a recovering job at 15 minutes.
    ("openapi-contract.yml", "openapi-contract", "timeout-minutes"): "30",
    ("mobile-app-checks.yml", "changes", "runs-on"): MOBILE_PR_RUNNER,
    # SCA-9085 (FC-blobless-checkout-truncated-hydration): each detect/scope job
    # now carries a 10-minute checkout ceiling and a 10-minute hydration
    # recovery that runs only when that checkout fails. The job ceiling must
    # admit both plus the existing detection budget, or a recovering checkout
    # is killed by its own timeout and reports as cancelled (the PR gate reads
    # that as superseded work, not a failure).
    ("mobile-app-checks.yml", "changes", "timeout-minutes"): "30",
    ("web-checks.yml", "changes", "timeout-minutes"): "30",
    # SCA-9851 (FC-shallow-checkout-fetch-outage-terminal): the shallow Web
    # Checks jobs now carry a 10-minute checkout ceiling and a 10-minute fetch
    # recovery under the same wall-clock retry window, so their ceilings must
    # admit both plus the lint/build work rather than cancelling a recovering
    # job at 15 minutes.
    ("web-checks.yml", "frontend-lint", "timeout-minutes"): "30",
    ("web-checks.yml", "build", "timeout-minutes"): "30",
    # SCA-10766 (FC-shallow-checkout-fetch-outage-terminal): Desktop Backend
    # Contracts' shallow checkouts now carry a 10-minute ceiling and a
    # 10-minute fetch recovery under the same wall-clock retry window, so the
    # job ceilings must admit both plus the existing work.
    ("desktop-backend-contracts.yml", "desktop-core-e2e-t0", "timeout-minutes"): "30",
    ("desktop-backend-contracts.yml", "contracts", "timeout-minutes"): "30",
    # SCA-10772 (FC-shallow-checkout-fetch-outage-terminal): Role Images' two
    # shallow checkouts now carry a 10-minute ceiling and a 10-minute fetch
    # recovery under the same wall-clock retry window, so the job ceilings must
    # admit both plus the existing image builds.
    ("role_images.yml", "roles", "timeout-minutes"): "80",
    ("role_images.yml", "edge", "timeout-minutes"): "65",
    ("mobile-app-checks.yml", "mobile-release-eligibility", "runs-on"): MOBILE_PR_RUNNER,
    # #26303 adds the advisory Pipeline Lab Scenarios job to the hermetic workflow: the committed lab
    # scenarios twice each on a local emulator and a Redis service. Budgeted in ci-budget.yaml (p50 7).
    ("backend-hermetic-e2e.yml", "pipeline-lab-scenarios", "runs-on"): "ubuntu-latest",
    ("backend-hermetic-e2e.yml", "pipeline-lab-scenarios", "timeout-minutes"): "30",
    # Lane 8 adds a port-map job to the reusable workflow. It is skipped on
    # the pinned nightly, and its PR and main-push budget is fixed here.
    ("backend-go-checks.yml", "port-tasks", "runs-on"): "ubuntu-latest",
    ("backend-go-checks.yml", "port-tasks", "timeout-minutes"): "90",
    ("backend-go-checks.yml", "port-task-tests", "runs-on"): "ubuntu-latest",
    # SCA-9085: the scope job's 15-minute ceiling no longer covers its 10-minute
    # checkout, the 10-minute hydration recovery that follows it, and the scope
    # work; 30 keeps a recovering checkout inside the line.
    ("backend-go-checks.yml", "port-task-tests", "timeout-minutes"): "30",
    # #25814 adds locked Python setup and an emulator replay to the Go check.
    # SCA-9202: its checkout is blobless with a 10-minute hydration recovery, as
    # in port-task-tests; 45 keeps a recovering checkout plus make check inside.
    ("backend-go-checks.yml", "check", "timeout-minutes"): "45",
    # SCA-8664 adds the always-reporting "Backend Go gate" job: a few seconds
    # of shell on pull requests and merge groups, skipped on the pinned nightly.
    ("backend-go-checks.yml", "gate", "runs-on"): SLIM_RUNNER,
    ("backend-go-checks.yml", "gate", "timeout-minutes"): "2",
    # iOS Compile Check: the 40-min ceiling sat below the measured cold path
    # (39:25 real steps + ~1 min post-job Post Setup Flutter cache save, run
    # 39634604539 attempt 1), cancelling a healthy cold job after every real
    # step passed. 50 restores wedge headroom; budget_p50 stays 19.
    ("mobile-app-checks.yml", "ios-compile-check", "timeout-minutes"): "50",
    # Dart Analyze & Tests: the 30-min ceiling sat below the measured suite
    # path — main's healthy runs took 27-29.6 min (run 41736391155: 29:36 for
    # 8207 tests) — so run 41693050609 was cancelled at the cap with all 7842
    # executed tests passing and ~360 unexecuted, failing Mobile Release
    # Eligibility downstream. 40 restored wedge headroom; budget_p50 stays 17.
    # 2026-12-02: the healthy path grew to 32:48-39:26 whole-job (suite alone
    # 26:31-34:51 plus ~1 min far-timezone verification; runs 46847539169,
    # 46850536550, 46883833443, 46948021123 attempt 2), so 40 sat at the
    # observed maximum: four attempts were cancelled at 40:11-40:30 with
    # "All tests passed!" already printed. 50 restores headroom above that
    # path; budget_p50 stays 17.
    # 2026-12-19: the healthy path measured 34:39-49:39 whole-job on main
    # (runs 50502156136, 50494013606, 50506687855, 50494780449, 50507302246)
    # and PR #29292 attempt 1 was cancelled at 50:14 with 14666 of 14679 tests
    # run and none hung (attempt 2 passed in 35:43), so 50 sat at the observed
    # maximum again. 65 restores headroom above that path; budget_p50 stays 17.
    ("mobile-app-checks.yml", "analyze-and-test", "timeout-minutes"): "65",
    # SCA-3899 splits the far-timezone pass into one job per zone so each suite
    # owns a 60-minute ceiling. The sequential pair spent 59m51s of steps on
    # top of a 2m36s prelude on the 2026-11-23 scheduled run (45113684750) and
    # was cancelled at the cap after both steps had passed.
    ("mobile-app-checks.yml", "dart-tests-pago-pago", "runs-on"): "ubuntu-latest",
    ("mobile-app-checks.yml", "dart-tests-pago-pago", "timeout-minutes"): "60",
    # Backend unit shard: the 15-min job ceiling includes runner setup, but
    # the step regression budget excludes it, leaving 180s for setup.
    # Setup measured 73-92s typical, 227s worst (run 39741901310 attempt 2:
    # checkout 72s, apt-get 155s), so 227s + 720s crossed the ceiling and the
    # shard was cancelled mid-run while still inside its step budget — four
    # such 917-920s walls in the week to 2026-10-22 (39741901310,
    # 39739120103, 39676205452, 39668020536). 20m held until the apt
    # cold-cache step needed recycling room. Run 40009383869 still exhausted
    # the Azure mirror slices; the step now uses official Ubuntu archives,
    # slices downloads only within 300s, and caps the whole install at 7m.
    # 25m held 720s tests + 72s checkout + 90s toolchain + 420s apt, leaving
    # 198s for cache save and post-actions (test_nightly_main_native_audio.py).
    # The test regression gate and warm-path walls stay unchanged, so
    # budget_p50 stays 8. 2026-10-26: the step budget rose 720s -> 900s with
    # measured evidence (selection growth 1727 -> 2319 files since #21259
    # drifted shard walls to 725-841s on unrelated PRs; see the workflow's
    # env comment), so the ceiling rises with it: 30m holds 900s tests + 72s
    # checkout + 90s toolchain + 420s apt, leaving 318s for cache save and
    # post-actions. The weighted eight-shard rebalance (#23767) later kept
    # the 720s step line and scaled the p50 forecast to 6; the 900s budget
    # still bounds every shard with headroom. 2026-12-08: the budget rose
    # 900s -> 1200s because the gate sat inside the wall distribution — run
    # 48172584347 started eight shards for the same 3254-file selection in one
    # minute and measured 505-909s, and shard 4's identical re-run passed at
    # 623s (see the workflow's env comment). The ceiling rises with it: 35m
    # holds 1200s tests + 72s checkout + 90s toolchain + 420s apt, leaving the
    # same 318s for cache save and post-actions. SCA-10761 (FC-blobless-checkout-
    # truncated-hydration): the sparse shard checkout now carries a 10-minute
    # ceiling and a 10-minute hydration recovery, and 55m admits both plus the
    # existing work budget so a recovering shard is not cancelled at 35m.
    ("backend-unit-tests.yml", "backend-unit-shard", "timeout-minutes"): "55",
    # SCA-10073: the guardrails 15m ceiling sat inside the wall distribution. Run
    # 50464042139 attempt 1 (PR #29035) was cancelled at 15m with 52% done on a
    # ~4.6x slower runner; the same commit passed attempt 2 in 324s (372s job),
    # and run 50422687889 passed at 893s of 900s (357s checkout + 528s tests).
    # 35m matches the unit shard hang bound; budget_p50 stays 3.
    ("backend-unit-tests.yml", "backend-unit-guardrails", "timeout-minutes"): "35",
    # SCA-3508: job 142419256104 hit the 20m ceiling after 18m57s of proofs.
    # Give the shared PR/nightly job five more minutes with the same proof list.
    # SCA-4852 (#27077): the proofs were cancelled twice at 25m; raised to 45m.
    ("backend-emulator-proofs.yml", "emulator-proofs", "timeout-minutes"): "45",
    # 2026-11-03 checkout stalls (run 41672443108): a trickling depth-one
    # fetch exceeded 300s without tripping Git's low-speed retry. Increase the
    # four test jobs' checkout caps 5->10 minutes and preserve test headroom
    # with exactly five extra job minutes; unit shard hang caps are pinned
    # above at 35.
    # 2026-12-10 truncated lazy blob pack (run 48612694343 attempt 1, job
    # 149401504096: "fatal: early EOF" / "could not fetch a599ea2... from
    # promisor remote", green on attempt 2): each blobless checkout keeps the
    # job alive and retries its hydration in a 5-minute recovery step, so every
    # ceiling here also carries those five minutes. Five more keeps the
    # pre-recovery work budget intact and out of the job ceiling: a job killed
    # by its own timeout reports as `cancelled`, which the PR merge gate reads
    # as superseded work rather than a failure.
    ("backend-hermetic-e2e.yml", "scope", "timeout-minutes"): "15",
    ("backend-hermetic-e2e.yml", "hermetic-e2e", "timeout-minutes"): "25",
    ("backend-hermetic-e2e.yml", "listen-pusher-stack-gauntlet", "timeout-minutes"): "30",
    ("backend-hermetic-e2e.yml", "sync-cloud-tasks-stack-gauntlet", "timeout-minutes"): "30",
    # These merge-group-only lanes self-scope so the queue path skips the
    # separate detector runner. They are excluded from the pinned nightly graph.
    ("backend-hermetic-e2e.yml", "hermetic-e2e-merge-group", "runs-on"): "ubuntu-latest",
    ("backend-hermetic-e2e.yml", "hermetic-e2e-merge-group", "timeout-minutes"): "25",
    ("backend-hermetic-e2e.yml", "listen-pusher-stack-gauntlet-merge-group", "runs-on"): "ubuntu-latest",
    ("backend-hermetic-e2e.yml", "listen-pusher-stack-gauntlet-merge-group", "timeout-minutes"): "30",
    ("backend-hermetic-e2e.yml", "sync-cloud-tasks-stack-gauntlet-merge-group", "runs-on"): "ubuntu-latest",
    ("backend-hermetic-e2e.yml", "sync-cloud-tasks-stack-gauntlet-merge-group", "timeout-minutes"): "30",
    # Mobile merge-group lanes use their own scope resolution after checkout,
    # and start only when one slim merge-group-scope runner selected them or
    # could not decide (SCA-9202: 96 of 120 groups selected no mobile lane).
    ("mobile-app-checks.yml", "merge-group-scope", "runs-on"): SLIM_RUNNER,
    ("mobile-app-checks.yml", "merge-group-scope", "timeout-minutes"): "15",
    ("mobile-app-checks.yml", "generated-files-merge-group", "runs-on"): "ubuntu-latest",
    ("mobile-app-checks.yml", "generated-files-merge-group", "timeout-minutes"): "20",
    ("mobile-app-checks.yml", "analyze-and-test-merge-group", "runs-on"): "ubuntu-latest",
    # Kept in sync with analyze-and-test's measured ceiling.
    ("mobile-app-checks.yml", "analyze-and-test-merge-group", "timeout-minutes"): "65",
    ("mobile-app-checks.yml", "journeys-hermetic-merge-group", "runs-on"): "ubuntu-latest",
    ("mobile-app-checks.yml", "journeys-hermetic-merge-group", "timeout-minutes"): "30",
    ("mobile-app-checks.yml", "android-compile-smoke-merge-group", "runs-on"): "ubuntu-latest",
    # SCA-6903: Gradle's Maven Central 429 retry window is shared by every
    # Android job (app/android/gradle.properties: 6 attempts from 10 s, 310 s)
    # and Flutter retries a throttled build once. The measured cold path is
    # ~11 min of runner/Flutter setup plus an 11-12 min cold Gradle build, so
    # two throttled attempts can reach ~33 min and the old 25-min caps turned a
    # recoverable throttle into a timeout. Every Android Gradle job takes the
    # emulator job's 35-min ceiling; p50 stays 13.
    ("mobile-app-checks.yml", "android-compile-smoke-merge-group", "timeout-minutes"): "35",
    ("mobile-app-checks.yml", "android-compile-smoke", "timeout-minutes"): "35",
    ("mobile-app-checks.yml", "android-unit-tests", "timeout-minutes"): "35",
    ("mobile-app-checks.yml", "android-unit-tests-merge-group", "runs-on"): "ubuntu-latest",
    ("mobile-app-checks.yml", "android-unit-tests-merge-group", "timeout-minutes"): "35",
    ("mobile-app-checks.yml", "android-emulator-checks-merge-group", "runs-on"): "ubuntu-latest",
    ("mobile-app-checks.yml", "android-emulator-checks-merge-group", "timeout-minutes"): "35",
    ("mobile-app-checks.yml", "ios-compile-check-merge-group", "runs-on"): "macos-26",
    ("mobile-app-checks.yml", "ios-compile-check-merge-group", "timeout-minutes"): "50",
    # Linux package smoke: the apt runtime-deps step budget is 20m (cold
    # cache on a degraded mirror measured ~40-45 KB/s pool throughput in
    # jobs 120062237675 and 120074210159 — ~14.4 min of pure download), and
    # a cold run also pays ~70s setup plus ~5m packaging/smoke. At the old
    # 20m ceiling the cold path was cancelled mid-packaging, and a cancelled
    # job never saves the apt cache (save-always: false), so every retry
    # stayed cold. 30m fits the cold path; warm runs still finish in ~7m,
    # so budget_p50 stays 7.
    ("desktop-windows-ci.yml", "build-linux", "timeout-minutes"): "30",
}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.nightly = (WORKFLOWS / "main_nightly_full.yml").read_text(encoding="utf-8")
        self.calls = dict(re.findall(r"(?m)^  ([\w-]+):\n    needs: source\n    uses: \./\.github/workflows/([\w-]+\.yml)$", self.nightly))

    def test_every_path_selected_pr_workflow_is_called(self):
        expected = set(NIGHTLY_ONLY_WORKFLOWS)
        for path in WORKFLOWS.glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            triggers = text.split("\njobs:\n", 1)[0]
            if re.search(r"(?m)^  pull_request:", triggers) and path.name not in PR_SCHEMA_WRITERS | PR_EVENT_ONLY_WORKFLOWS:
                if path.name == "mobile-pr-checks.yml":
                    self.assertIn("uses: ./.github/workflows/mobile-app-checks.yml", text)
                    expected.add("mobile-app-checks.yml")
                else:
                    expected.add(path.name)
        self.assertEqual(set(self.calls.values()), expected)

    def test_slow_timing_checks_are_pinned_nightly_and_manually_dispatchable(self):
        worker = (WORKFLOWS / "backend-slow-timing-tests.yml").read_text(encoding="utf-8")
        triggers = worker.split("\npermissions:\n", 1)[0]
        self.assertEqual(re.findall(r"(?m)^  ([a-z_]+):$", triggers), ["workflow_call", "workflow_dispatch"])
        self.assertIn("      - backend-slow-timing-tests\n", jobs(self.nightly)["report"])

    def test_priority_author_policy_stays_aligned_and_candidate_has_read_only_access(self):
        dispatcher = jobs((WORKFLOWS / "mobile-pr-checks.yml").read_text(encoding="utf-8"))
        worker = jobs((WORKFLOWS / "mobile-app-checks.yml").read_text(encoding="utf-8"))
        ui = jobs((WORKFLOWS / "ui-author-approval.yml").read_text(encoding="utf-8"))
        policies = [re.findall(r"fromJSON\('\[([0-9,]+)\]'\)", job) for job in
                    (dispatcher["route"], worker["admit"], ui["priority"])]
        self.assertEqual(policies, [["20745917,43514161,9387252"]] * 3)
        self.assertNotIn(": write", dispatcher["standard"])
        self.assertIn("issues: read", dispatcher["standard"])
        self.assertNotIn("issues: write", (WORKFLOWS / "mobile-app-checks.yml").read_text(encoding="utf-8"))
        for name in ("changes", "mobile-release-eligibility"):
            self.assertIn("needs.admit.outputs.priority", worker[name])

    def test_skipped_optional_admission_keeps_selected_mobile_suites_runnable(self):
        worker = jobs((WORKFLOWS / "mobile-app-checks.yml").read_text(encoding="utf-8"))
        for name, body in worker.items():
            if "    needs: changes\n" in body:
                self.assertIn("    if: >-\n      !cancelled() && needs.changes.result == 'success'\n      && (", body, name)

    def test_pr_schema_writers_stay_outside_the_offline_nightly_graph(self):
        self.assertTrue(PR_SCHEMA_WRITERS.isdisjoint(self.calls.values()))
        for filename in PR_SCHEMA_WRITERS:
            text = (WORKFLOWS / filename).read_text(encoding="utf-8")
            self.assertIn('firestore-schema-', text)
            self.assertIn('id-token:', text)
            self.assertIn('--provision-missing', text)

    def test_nightly_does_not_implement_tests_or_inherit_secrets(self):
        self.assertIn("cron: '7 11 * * *'", self.nightly)
        self.assertIn("  workflow_dispatch:", self.nightly)
        self.assertIn("  cancel-in-progress: true", self.nightly)
        self.assertNotIn("secrets:", self.nightly)
        self.assertNotIn("secrets.", self.nightly)
        self.assertIn("          ref: main", self.nightly)
        self.assertEqual(self.nightly.count("nightly_main_sha: ${{ needs.source.outputs.main_sha }}"), len(self.calls))
        self.assertEqual(set(jobs(self.nightly)) - set(self.calls), {"source", "report"})

    def test_checkouts_are_pinned_and_external_writer_jobs_are_disabled(self):
        for filename in self.calls.values():
            text = (WORKFLOWS / filename).read_text(encoding="utf-8")
            with self.subTest(workflow=filename):
                self.assertIn("  workflow_call:", text)
                checkout_scope = text
                if filename == "backend-go-checks.yml":
                    # Main-push port processing and pull-request scoping are
                    # event-specific. Only the reusable check job participates
                    # in the pinned nightly checkout contract.
                    checkout_scope = jobs(text)["check"]
                if filename == "mobile-app-checks.yml":
                    admit = jobs(text)["admit"]
                    self.assertIn("github.event_name == 'pull_request'", admit)
                    self.assertIn("ref: ${{ job.workflow_sha }}", admit)
                    checkout_scope = checkout_scope.replace(admit, "")
                self.assertEqual(len(re.findall(r"uses: actions/checkout@", checkout_scope)),
                                 checkout_scope.count("ref: ${{ inputs.nightly_main_sha || github.sha }}"))
                # Scripts that read GITHUB_SHA see the workflow-file commit, not the checkout.
                if "preflight_public_build_config.py" in text:
                    self.assertIn('--ref "${{ inputs.nightly_main_sha || github.sha }}"', text)
                for name, body in jobs(text).items():
                    if "actions: write" in body:
                        self.assertRegex(body, r"if: .*github.event_name == 'merge_group' && failure\(\)", name)
                    if "issues: write" in body or "id-token: write" in body:
                        self.assertRegex(body, r"if: .*inputs\.nightly_main_sha == ''", name)

    def test_nightly_callers_grant_callee_permissions(self):
        levels = {"none": 0, "read": 1, "write": 2}
        nightly_permissions = permissions(self.nightly, 0) or {}
        violations = []
        for caller, caller_body in jobs(self.nightly).items():
            callee = re.search(r"(?m)^    uses: \./\.github/workflows/([\w-]+\.yml)$", caller_body)
            if not callee:
                continue
            filename = callee.group(1)
            caller_permissions = permissions(caller_body, 4)
            if caller_permissions is None:
                caller_permissions = nightly_permissions

            callee_text = (WORKFLOWS / filename).read_text(encoding="utf-8")
            callee_workflow_permissions = permissions(callee_text, 0)
            for callee_job, body in jobs(callee_text).items():
                callee_permissions = permissions(body, 4)
                if callee_permissions is None:
                    callee_permissions = callee_workflow_permissions
                if callee_permissions is None:
                    # An undeclared callee permission map inherits the caller's ceiling.
                    continue
                for permission, requested in callee_permissions.items():
                    granted = caller_permissions.get(permission, "none")
                    if levels[requested] > levels[granted]:
                        violations.append(
                            f"nightly job '{caller}' grants {permission}:{granted}, "
                            f"but callee job '{callee_job}' in '{filename}' requests "
                            f"{permission}:{requested}"
                        )
        self.assertEqual(violations, [], "\n".join(violations))

    def test_reusable_jobs_keep_their_existing_runner_and_timeout(self):
        # Compare with this tree's integration base, never a newer main fetched
        # after a nightly pinned its source (that would create a false red).
        base = subprocess.run(["git", "merge-base", "origin/main", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
        for filename in self.calls.values():
            shown = subprocess.run(["git", "show", f"{base}:.github/workflows/{filename}"],
                                   cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
            if shown.returncode != 0:
                # A workflow this PR adds has no earlier budget to keep; ci-budget.yaml covers it.
                continue
            baseline = shown.stdout
            before, after = jobs(baseline), jobs((WORKFLOWS / filename).read_text(encoding="utf-8"))
            coordinators = {name for name in after if name.startswith("cancel-failed-")}
            for name in coordinators:
                self.assertIn("    runs-on: ubuntu-latest\n", after[name])
                self.assertIn("    timeout-minutes: 1\n", after[name])
            approved_jobs = {
                name for workflow, name, field in INTENTIONAL_BUDGET_CHANGES
                if workflow == filename and field == "runs-on"
            }
            added_jobs = ADDED_NIGHTLY_JOBS.get(filename, set())
            self.assertEqual(
                set(before) - REMOVED_NIGHTLY_JOBS.get(filename, set()) | approved_jobs | added_jobs | coordinators,
                set(after),
                filename,
            )
            for name in after:
                if name in coordinators or name in added_jobs:
                    # The job is push-only; the CI budget inventory owns its runner and frequency.
                    continue
                for field in ("runs-on", "timeout-minutes"):
                    pattern = rf"(?m)^    {field}:.*$"
                    after_values = re.findall(pattern, after[name])
                    pinned = INTENTIONAL_BUDGET_CHANGES.get((filename, name, field))
                    if pinned is not None:
                        self.assertEqual([f"    {field}: {pinned}"], after_values, (filename, name, field))
                        continue
                    self.assertEqual(re.findall(pattern, before.get(name, "")), after_values, (filename, name, field))

    def test_web_checks_shallow_checkouts_retry_through_a_github_outage(self):
        """SCA-9851: a brief github.com outage must not red a clean Web Checks commit.

        Build job 155418041289 in run 50375384007 attempt 1 died inside its
        shallow fetch-depth: 1 checkout with `RPC failed; curl 56 GnuTLS recv
        error (-110)` / `protocol error: bad pack header` and two
        `Failed to connect to github.com` retries; attempt 2 of the same commit
        passed. The blobless changes checkout already had a bounded recovery,
        but the shallow frontend-lint and build checkouts had none and
        actions/checkout's own retries span only about 40 s.
        """
        text = (WORKFLOWS / "web-checks.yml").read_text()
        self.assertEqual(shallow_checkout_recovery_gaps(text), [])
        shallow_jobs = [
            name for name, job_text in jobs(text).items()
            if any(
                "uses: actions/checkout@" in step and "filter: blob:none" not in step
                for step in steps(job_text)
            )
        ]
        self.assertEqual(shallow_jobs, ["frontend-lint", "build"])

    def test_adversarial_web_checks_checkout_recovery_removal_detected(self):
        text = (WORKFLOWS / "web-checks.yml").read_text()
        self.assertEqual(shallow_checkout_recovery_gaps(text), [])
        for tamper, replacement in (
            ("continue-on-error: true", "continue-on-error: false"),
            ("if: steps.checkout.outcome == 'failure'", "if: success()"),
            ("TARGET_SHA: ${{ inputs.nightly_main_sha || github.sha }}", "TARGET_SHA: ${{ github.ref }}"),
            ("git diff --quiet HEAD --", "true"),
            ("git checkout --progress --force", "git checkout"),
            ("--depth=1", "--depth=2"),
            ("retry_deadline=$(( SECONDS + 480 ))", "retry_deadline=$(( SECONDS + 90 ))"),
            ("remaining=$(( retry_deadline - SECONDS ))", "remaining=0"),
            ("exit 1", "exit 0"),
        ):
            self.assertIn(tamper, text)
            mutated = text.replace(tamper, replacement)
            self.assertTrue(shallow_checkout_recovery_gaps(mutated), tamper)
        # The sweep keys on actions/checkout@, not the step's display name.
        renamed = text.replace("name: Checkout code", "name: Fetch source")
        self.assertEqual(shallow_checkout_recovery_gaps(renamed), [])

    def test_desktop_backend_contracts_shallow_checkouts_retry_through_a_github_outage(self):
        """SCA-10766: a brief github.com outage must not red Desktop Backend Contracts.

        Run 50375987632 attempt 1 (contracts job 155414942884, PR 29187) died
        inside its shallow checkout with `RPC failed; curl 92 HTTP/2 stream 3
        was not closed cleanly: CANCEL (err 8)` / `fatal: protocol error: bad
        pack header`, then two failed retries including `Failed to connect to
        github.com port 443`; attempt 2 of the same commit passed. Run
        50375330933 attempt 1 (contracts job 155412647779) hit the same
        signature in the same outage window. Neither shallow checkout had a
        recovery step, and actions/checkout's own retries span only about 40 s.
        """
        text = (WORKFLOWS / "desktop-backend-contracts.yml").read_text()
        self.assertEqual(shallow_checkout_recovery_gaps(text), [])
        shallow_jobs = [
            name for name, job_text in jobs(text).items()
            if any(
                "uses: actions/checkout@" in step and "filter: blob:none" not in step
                for step in steps(job_text)
            )
        ]
        self.assertEqual(shallow_jobs, ["desktop-core-e2e-t0", "contracts"])

    def test_adversarial_desktop_backend_contracts_checkout_recovery_removal_detected(self):
        text = (WORKFLOWS / "desktop-backend-contracts.yml").read_text()
        self.assertEqual(shallow_checkout_recovery_gaps(text), [])
        for tamper, replacement in (
            ("continue-on-error: true", "continue-on-error: false"),
            ("if: steps.checkout.outcome == 'failure'", "if: success()"),
            ("TARGET_SHA: ${{ inputs.nightly_main_sha || github.sha }}", "TARGET_SHA: ${{ github.ref }}"),
            ("git diff --quiet HEAD --", "true"),
            ("git checkout --progress --force", "git checkout"),
            ("--depth=1", "--depth=2"),
            ("retry_deadline=$(( SECONDS + 480 ))", "retry_deadline=$(( SECONDS + 90 ))"),
            ("remaining=$(( retry_deadline - SECONDS ))", "remaining=0"),
            ("exit 1", "exit 0"),
        ):
            self.assertIn(tamper, text)
            mutated = text.replace(tamper, replacement)
            self.assertTrue(shallow_checkout_recovery_gaps(mutated), tamper)

    def test_role_images_shallow_checkouts_retry_through_a_github_outage(self):
        """SCA-10772: a brief github.com outage must not red Role Images.

        Role Images run 50374238409 attempt 1 (listen-edge image job
        155408840933, push on main 014c3c56) died inside its shallow
        fetch-depth: 1 checkout with `RPC failed; curl 92 HTTP/2 stream 3 was
        not closed cleanly: CANCEL (err 8)` / `fatal: early EOF`, then two
        failed retries including `fatal: protocol error: bad pack header`;
        attempt 2 of the same commit passed. Neither shallow checkout had a
        recovery step, and actions/checkout's own retries span only about 40 s.
        """
        text = (WORKFLOWS / "role_images.yml").read_text()
        self.assertEqual(shallow_checkout_recovery_gaps(text), [])
        shallow_jobs = [
            name for name, job_text in jobs(text).items()
            if any(
                "uses: actions/checkout@" in step and "filter: blob:none" not in step
                for step in steps(job_text)
            )
        ]
        self.assertEqual(shallow_jobs, ["roles", "edge"])

    def test_adversarial_role_images_checkout_recovery_removal_detected(self):
        text = (WORKFLOWS / "role_images.yml").read_text()
        self.assertEqual(shallow_checkout_recovery_gaps(text), [])
        for tamper, replacement in (
            ("continue-on-error: true", "continue-on-error: false"),
            ("if: steps.checkout.outcome == 'failure'", "if: success()"),
            ("TARGET_SHA: ${{ inputs.nightly_main_sha || github.sha }}", "TARGET_SHA: ${{ github.ref }}"),
            ("git diff --quiet HEAD --", "true"),
            ("git checkout --progress --force", "git checkout"),
            ("--depth=1", "--depth=2"),
            ("retry_deadline=$(( SECONDS + 480 ))", "retry_deadline=$(( SECONDS + 90 ))"),
            ("remaining=$(( retry_deadline - SECONDS ))", "remaining=0"),
            ("exit 1", "exit 0"),
        ):
            self.assertIn(tamper, text)
            mutated = text.replace(tamper, replacement)
            self.assertTrue(shallow_checkout_recovery_gaps(mutated), tamper)

    def test_mobile_admit_checkout_and_candidate_fetch_retry_through_a_github_outage(self):
        """SCA-10315: priority admission must ride out a brief github.com outage.

        Mobile PR Checks run 50377052731 attempt 1 (job 155421790304, PR
        29189) and run 50377325162 attempt 1 (job 155423616275) failed the
        Priority / Verify priority runner admission checkout with
        `Failed to connect to github.com port 443` and `could not fetch
        a599ea2... from promisor remote`; both commits passed on attempt 2.
        The sparse blobless checkout needs a bounded hydration recovery, and
        the verify step's candidate fetch needs its own retry.
        """
        admit = jobs((WORKFLOWS / "mobile-app-checks.yml").read_text())["admit"]
        admit_steps = steps(admit)
        checkout = next(step for step in admit_steps if "uses: actions/checkout@" in step)
        self.assertIn("id: checkout\n", checkout)
        self.assertIn("continue-on-error: true", checkout)
        self.assertIn("timeout-minutes: 5", checkout)
        self.assertIn("ref: ${{ job.workflow_sha }}", checkout)
        self.assertIn("filter: blob:none", checkout)
        self.assertIn("sparse-checkout: .github/workflows", checkout)
        recovery = admit_steps[admit_steps.index(checkout) + 1]
        self.assertTrue(recovery.startswith("name: Recover checkout after a truncated fetch\n"))
        self.assertIn("if: steps.checkout.outcome == 'failure'", recovery)
        self.assertIn("timeout-minutes: 5", recovery)
        self.assertIn("TARGET_SHA: ${{ job.workflow_sha }}", recovery)
        self.assertIn("SPARSE_PATTERNS: .github/workflows", recovery)
        for needed in (
            "retry_deadline=$(( SECONDS + 240 ))",
            "while :; do",
            "remaining=$(( retry_deadline - SECONDS ))",
            "sleep_for=$(( remaining / 2 ))",
            "--filter=blob:none --depth=1",
            "git sparse-checkout init --cone",
            "git sparse-checkout set",
            'git checkout --progress --force "$TARGET_SHA"',
            "git diff --quiet HEAD --",
        ):
            self.assertIn(needed, recovery)
        self.assertTrue(recovery.rstrip().endswith("exit 1"))

        verify = next(step for step in admit_steps if "id: verify\n" in step)
        self.assertIn("timeout-minutes: 5", verify)
        for needed in (
            "retry_deadline=$(( SECONDS + 240 ))",
            "while :; do",
            "remaining=$(( retry_deadline - SECONDS ))",
            "sleep_for=$(( remaining / 2 ))",
            'git fetch --no-tags --filter=blob:none --depth=1 origin "$CANDIDATE"',
        ):
            self.assertIn(needed, verify)
        self.assertIn("exit 1", verify)


if __name__ == "__main__":
    unittest.main()
