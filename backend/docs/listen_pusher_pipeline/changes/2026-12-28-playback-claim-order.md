# Save the recordings closest to expiry first

[Playback saver claims](../audio-custody-and-playback.md#playback-saver-claims) walk the staged-copy age
index across the whole queue. Retry time decides eligibility. The oldest published, unsaved copy decides
priority. At most one place can favor a recent publication, and only outside the ten-day expiry window.

A recent recording already selected counts. For the last place, workerd checks the current age page and
the newest 256 due retry marks. Other recent recordings keep their expiry order.

The walk starts 14 days back, or seven days back from January 11, 2027 at 18:00 UTC. Settlement
stopped deleting staged copies on December 23, 2026 at 04:29 UTC. A copy written before that cutoff
and settled at or after it keeps its place in write order. The walk skips names left by earlier
settlements after taking each page. Sessions with only deleted names come last so the saver can
settle missing copies.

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
