# Save the recordings closest to expiry first

[Playback saver claims](../audio-custody-and-playback.md#playback-saver-claims) walk the staged-copy age
index across the whole queue. Retry time decides eligibility. The oldest published, unsaved copy decides
priority. At most one place can favor a recent publication, and only outside the ten-day expiry window.

A recent recording already selected counts. For the last place, workerd checks the current age page and
the newest 256 due retry marks. Other recent recordings keep their expiry order.

Each workerd process remembers the first waiting copy’s age for at most ten minutes. It includes locked
sessions and revisits earlier leases when due. A fresh walk starts after nine minutes or on restart,
so an old recording marked behind the walk can rejoin the queue. A long walk can span several requests.
Workerd checks its 750 ms budget between pages, returns any leases so far and resumes on the next request.
An empty batch during that walk does not establish that the queue drained. The Python saver waits 60–70
seconds after a short batch.

A walk starts at the oldest copy the bucket can still hold: at most 14 days back (seven from January 11,
2027 at 18:00 UTC), and never before December 23, 2026 at 04:29 UTC. Until then settlement deleted the
staged copy but left its name on the row. Sessions with older copies only are offered after the walk,
so the saver can settle them as missing. A copy written before that moment and settled after it still
exists and also waits until the end, so save any that expire sooner by exact ID first.

[Postgres tests(../../../../backend-go/internal/adapters/sessionstore/audio_claim_test.go)
cover the plan, the page boundary and concurrent refresh. [Worker tests](../../../../backend-go/cmd/workerd/session_audio_claim_test.go)
cover simultaneous claims, old marks, retries and the retention change.

Workerd can roll forward or back independently of the Python saver. Leases, credit, routes, flags and
schema stay the same.
