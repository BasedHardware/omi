# GPU results pass a held vendor-route head (rule `gpu_past_held_head`, off)

**What changed.** A new per-account rule, `gpu_past_held_head`, in the reliability-experiments flag store
(`backend/config/reliability_experiments.py`). When an owner's merge head is a ready vendor-route result held as
provider backlog, a ready GPU result behind it that has been ready for the head wait commits past it, through the
same in-transaction prefix check as the dead-head bypass. The bypass runs only after a successful fresh check found
no fresh result that should commit first (SCA-7739, #27857); a failed or pending fresh check defers it. The depth cap,
record siblings, the engine pin and the privacy fence still decide. Passed rows append later as `late_capture`.
Contract: B17 in `backend-go/docs/contracts/batch.md` (a configured policy may let a later ready item pass a blocked
head after revalidation). Serving detail: `backend/docs/batch-pipeline-serving.md`, "Fresh-first merge and GPU
priority".

**Why.** In the week of Dec 7, 10 of 13 accounts in the "recordings waiting on the server" support stage were blocked
server-side, against a third of a random control group. 71% of those accounts' held minutes were ready GPU results waiting
behind a held vendor-route head (37% in the control group). The dead-head bypass did not fire for any of 132 sampled
accounts, because none had a dead head.

**Rollout.** Off for everyone; no prod rule is added. Turning it on is the pipeline owner's call, account by account.
This lane does not draw on the fleet `backlog_release` token bucket (only the per-owner cap of 16), so decide on fleet
pacing before 10%. Rollback: remove the rule's accounts; behavior returns to waiting behind a held head.

**Evidence.** PR #27854 (rule and tests), PR #27857 (fresh-check requirement); unit suite
`backend/tests/unit/test_batch_pipeline_gpu_past_held_head.py`.
