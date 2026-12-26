# Continue a parked external Go handback (#29267)

Release operators only. Run from `backend/` in a trusted Sync runtime with its production identity, named Firestore database, Step 0 allowlist, session edge secret and internal workerd URL and audience. Keep workerd available and the production ramp locked by `lead`. Any percent works; pass the live ramp revision, which the script compares with the stored one. Use a single operator process and disable job retries. This procedure never parks owners, submits audio, changes the ramp or releases held work.

## Select in memory

Use the authorized read-only drain screen in the same private process that launches the child. The screen must supply an approved set of exact owner IDs from the workerd database. Use the original `uid` on `session_engine_seals` joined to committed `session_external_receipts` on the same UID and epoch. Match `privacy_owner_key(uid)` to the selected Firestore owner document ID. Never reverse a digest, enumerate profiles, or use the aggregate report as input. Require a unique match, the exact sealed epoch, external `to_python`, a nonempty cursor matching a committed content ID and no outstanding drain blockers. Check the corresponding Go handle and cancellation status against the ledger. Prefer a stationary cursor at the last committed receipt. Discard ambiguous matches.

Keep the observed ramp revision and each approved row `[uid, epoch, cursor]` in memory. The child reads the current user profile, deletion and privacy state itself. Pass only the selected rows via an anonymous stdin pipe. No shell interpolation, command-line identifiers, temporary files, tracing or input logging. Example inside the authorized screen, with Python 3.11 and the Sync dependencies installed:

```python
import json
import subprocess
import sys

def invoke(revision, rows, *flags):
    result = subprocess.run(
        [sys.executable, "-m", "scripts.go_handback_continue", *flags],
        input=json.dumps([revision, rows]).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    expected = b"outcome=complete\n" if flags else b"outcome=eligible\n"
    if result.returncode or result.stdout != expected:
        raise SystemExit("Stop and re-screen. A call may have committed.")
```

1. Dry-run one approved owner with `invoke(revision, [canary])`. This checks Firestore eligibility only. It makes no workerd request.
2. On explicit release approval use `invoke(revision, [canary], "--apply-canary")` with the same input. Require completion. Verify the new Python epoch, cleared external marker and absent cursor, intact handle and cancellation replay, and no increase in custody conflicts or handback errors before widening.
3. Dry-run up to five new distinct owners with `invoke(revision, targets)`. Then use `invoke(revision, [canary, *targets], "--apply-after-canary")` with the original canary row. The script verifies its completed state and never calls handback for it again. Keep the same ramp revision. Repeat only after reviewing the previous result.

Each owner gets at most two ordinary guarded calls, including the empty-page proof, with a two-second pause before each. The helper owns sealing and any transactional receipt projection or epoch transition. The script checks the exact pin and cursor before calling and reads back state even on a failed call. The helper takes an epoch, so the checks cannot atomically lock the ramp or distinguish an identical concurrent upload retry. Completion describes observed state, not attribution to this process.

`outcome=page_limit` or `outcome=stopped` exits 1 and ends the batch. Stop on missing output too. Earlier calls may have committed. Re-screen from live sources before authorizing any further attempt. Never roll back a cursor, rewrite a receipt or force a pin.
