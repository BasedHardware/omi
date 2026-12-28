# Session audio can be in two folders

Audio sent to workerd is stored in
`batch-pipeline/<namespace>/session-staging/owners/<sha256(uid)>/<chunk>/audio`, which the bucket
deletes by age. A second folder, `batch-pipeline/<namespace>/session-waiting/owners/...`, has the same
layout and no age rule. Nothing writes there yet. The code that looks for an owner's session audio now
looks in both, so that audio can be moved there later:

| What | Where |
| --- | --- |
| Erasure of a recording or an account, and of audio that is no longer kept | `RemoveStaged` in `backend-go/internal/adapters/batchobjects` |
| Account wipe and the late sweep of the staging folders | `purge_go_staging_owner` in `backend/utils/batch_pipeline/retention.py` |
| Check a week after an account deletion | `backend/services/users/account_deletion_recheck.py` |
| Account export | `backend/utils/support/dsar_export_audio.py` |
| Legal hold: place, status and release | `backend/utils/support/holds.py` |

- An erasure is complete only when both folders are empty. A folder that cannot be listed, a delete that
  fails or a held file leaves it open, and the next try starts with the first folder again.
- Erasure of one recording deletes only the chunks of that recording, in both folders.
- The first folder is always listed before the second. A copy made in between is then seen twice, never missed.
- A chunk in both folders is one sound and is exported once.
- `workerd preflight` also lists the second folder. It fails if it may not.

An empty folder costs one more list in each Go erasure and at most two in each sweep of a namespace.
The folder names are `SessionRoots` in Go and `SESSION_AUDIO_FOLDERS` in Python. A test on each side
compares them with `session_folders.json`.

No row, message or answer changes, so Go and Python can be rolled out or back in any order. The bucket
rules and the reads by a stored address are as before.
