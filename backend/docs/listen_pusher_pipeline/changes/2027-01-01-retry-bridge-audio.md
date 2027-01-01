# Retry a missing bridge audio destination

[Manual merge](../conversation-lifecycle.md#manual-merge-and-live-audio) can find a deleted donor whose cleanup
revision is current and whose audio destination is empty. The bridge can leave that state when cloud sync is off
or a late upload invalidates a previous copy. The API considers only direct donors of the requested sources.
A missing row, broken redirect, stale cleanup, different destination or uncertain evidence keeps HTTP 409.

With cloud sync enabled, the API replays the same strict, idempotent copy as the sync bridge. It performs storage
I/O outside Firestore transaction retries. Each copy gets a fresh consent check. Publication checks the source revision, redirect,
tombstones and donor update time before recording the destination. The claim checks the donor versions returned
by that commit and the original survivor revisions. The job carries sync upload revisions through transfer.

With sync off, the API never copies the donor. The verified Listen and Pusher drain is required. Checks include
active writers, record uploads, unresolved archive intake, all route reservations and every object generation in
the private, derived and regional cleanup prefixes. A metadata scan also checks linked private originals. More
than 1,000 entries per original prefix, unknown links, a separate canonical pack store or a failed lookup
leave the merge unavailable. Each check uses up to 17 prefix probes per donor plus two owner listings.
Immediately before transfer the worker checks storage again. The seal transaction rechecks the writer and
source revisions, donor update times, eligibility, consent and routes. A change rolls the provisional merge
back. An empty result belongs only to that job. The merged conversation inherits the redirect and retains the
donor with a null audio destination.

Each sync chunk upload attempt or bridge copy to GCS adds one field to the destination's
`sync_audio_writers` map. Settled uploads, rejected creates and failed bridge copies release their token.
A partial bridge copy is safe to replay because the donor remains available and the receipt is still missing.
Registration and settlement each commit one write without invalidating Home. Registration advances
`sync_audio_upload_revision` for a chunk. Active or completed uploads invalidate earlier observations.
Registration failures, including a missing row, return to sync for retry before acknowledgement. Neither
full chunks nor partial slices may write without a token. A missing bridge target stays absent and the
donor keeps its copy debt. An uncertain chunk upload leaves its token in place with no automatic expiry.

Pusher registers before buffering original PCM in durable outbox mode. Its later batch uploads project
committed originals. The writer may already have settled by then, but stored originals and reservations
block an empty proof. Keep the durable outbox enabled for this rollout.

Keep manual merge paused until the Python API, merge workers and sync writers all serve this code and older
uploads have drained. Keep Go merge workers out of this path. Pause admission again before rolling back.
The separate Listen drain receipt and guard are unchanged.
[Regression cases](../../../tests/unit/test_listen_merge_writers.py) use synthetic Firestore and storage.
