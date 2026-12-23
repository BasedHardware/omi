# Preflight report for PR #29756

**Result: every requested check passed. No failures.**

- Commit tested: `1451d42ab4c4c31d66c7f376760f0458a9f45158` (the PR's head when this report was written)
- Compared with: `origin/main` at `de05edb61287b0fb8a30f387d7a41bdc65b67c37`, merge base `2bea73d70f13a378f487b0d7e7f320387712e091`
- The PR was tested as it stands, not merged with main. Main has 19 commits the PR doesn't.
- Date: 2026-12-23 (UTC)

## Requested checks

| Check | Command | Exit code | Minutes | Result |
|---|---|---|---|---|
| Setup | `make setup` | 0 | 0.3 | hooks and backend environment installed |
| PR preflight, all tiers | `bash scripts/dev-harness/run-python.sh .github/scripts/pr_preflight.py --lane local --tier all --base origin/main` | 0 | 4.9 | 74 of 74 checks reported PASS |
| ci-tier unit tests | `cd .github/actions/ci-tier && python -m unittest -q test_plan_backend_unit_selection test_backend_unit_scope` | 0 | 0.2 | 49 passed |
| Live gate replay | `cd backend && bash test.sh tests/unit/test_live_gate_replay.py` | 0 | 0.1 | 55 passed, 1,267 `slow` tests deselected (run below) |
| Record token lease | `cd backend && bash test.sh tests/unit/test_record_token_lease_ci.py` | 0 | 0.1 | 15 passed |
| Workflow contracts | `cd backend && bash test.sh tests/unit/test_workflow_contracts.py` | 0 | 0.8 | 167 passed |

These ran at the same time on one machine, so each time is probably higher than it would be alone.

## Extra checks, to close gaps in the above

| Check | Command | Exit code | Minutes | Result |
|---|---|---|---|---|
| Slow guardrail lane, which this PR changes | `PYTHON=<backend venv python> bash backend/scripts/run-slow-guardrails-ci.sh` | 0 | 5.1 | live gate replay: 1,267 passed in 4.0 min; other files: 790 passed in 5.0 min |
| PR metadata checks, in a full-history clone | `pr_preflight.py --lane local --base origin/main --metadata-only --repository BasedHardware/omi --pr-number 29756` | 0 | 2.7, mostly cloning | 5 of 5 passed |

Why they were needed:

- `test.sh` leaves out `slow` tests, and most of `test_live_gate_replay.py` is marked `slow`.
- The main preflight run was on a detached commit, so it found no PR metadata and used an empty PR body.
- In that run, `failure-class-guard-artifact-ratchet` reported PASS but had skipped itself because the clone is shallow. It ran and passed in the full-history clone.

## Failures

None, so nothing needed comparing with origin/main.

## Machine

4 CPUs (Intel Xeon, 2.10 GHz), 15.7 GiB memory, Linux. Backend tests and preflight used Python 3.11.15; the ci-tier tests used the machine's `python`, 3.13.18.

## Not run here

- `pr-file-overlap-guard` reported PASS but skipped itself: it needs GitHub API context that this local run did not supply.
- One unit test in `pr-preflight-contract-tests` was skipped (`OK (skipped=1)`).
- The changed GitHub workflows (`backend-emulator-proofs.yml`, `backend-go-checks.yml`, `release-eligibility.yml`) can't execute here. Only their static contract tests ran.
- `backend/scripts/run-emulator-proofs.sh`, `backend/scripts/prepare_backend_unit_shards.sh`, the full backend unit suite and the Go `make check` were not requested and not run directly. The PR's runner-minute savings were not measured.
