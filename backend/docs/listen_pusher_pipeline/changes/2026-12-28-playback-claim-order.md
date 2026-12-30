# Save the recordings closest to expiry first

[Playback saver claims](../audio-custody-and-playback.md#playback-saver-claims) walk the staged-copy age
index across the whole queue. Retry time decides eligibility. The oldest published, unsaved copy decides
priority. At most one place can favor a recent publication, and only outside the ten-day expiry window.

A recent recording already selected counts. For the last place, workerd checks the current age page and
the newest 256 due retry marks. Other recent recordings keep their expiry order.

The walk starts 21 days back, the longest Delete rule that workerd and apid accept, or seven days back
from January 27, 2027 at 00:00 UTC. The ten-day expiry window follows the 14-day rule. Settlement
deleted most staged copies until December 23, 2026 at 04:29 UTC but left their names. Some still exist
and the row cannot tell which, so they keep their place in write order. The saver checks each object
once and settles a missing one for good. Its first hours can therefore report many `staged_missing`.

Workerd skips owners with storage off, deletion in progress or a pending staging purge. Their retry
marks stay in place. A refresh after 59 minutes picks up owners who have enabled storage again.
A mark added to an old recording is seen within an hour. Locked sessions keep their place and
the walk revisits earlier leases when due.

Workerd checks its five-second budget between pages. If it stops after advancing or taking leases,
it returns the leases so far with `"more": true`. A caller waiting on another cold walk can also
receive that hint with an empty batch. The saver waits one second and checks shutdown and credit
before claiming again. Other short batches keep the 60–70 second wait.

[Postgres tests](../../../../backend-go/internal/adapters/sessionstore/audio_claim_test.go)
cover the plan, the page boundary and concurrent refresh. [Worker tests](../../../../backend-go/cmd/workerd/session_audio_claim_test.go)
cover simultaneous claims, old marks, retries and the retention change.

Workerd can roll forward or back independently of the Python saver. Leases, credit, routes, flags and
schema stay the same.
