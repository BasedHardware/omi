# Conversations v3 and enrichment worker reliability

The v3 memory sweep normalizes snapshot timestamps before skipping fresh work. If the revision
is unavailable, the row still goes through the existing ownership and source checks. Outline
lease updates retry expired Firestore transaction IDs on fresh transactions and keep the existing
reconcile retry response when those attempts run out.
[Reconcile retry contract](../../listen_pusher_pipeline.mdx).

The daily legacy-user task uses at most 10,001 reads. It publishes the first 10,000 rows' count
and flags an incomplete result when the extra row exists. Conversation metadata updates compare
the prepared values against the snapshot they already loaded and skip identical literal patches.

An accepted conversation erasure waits an hour when the account deletion marker fences projection
writes. The preflight adds one marker read per otherwise eligible erasure attempt. The canonical
apply check still fences deletions that start after preflight. Unreadable and malformed state
continue through the failed-job retry path.

Enrichment keeps redirected debt parked if its canonical obligation was age-gated. The consumer
and sweep repair parked rows that still have a due time or remain active. The age gate also uses
the start of a live-target or pending-bridge deferral, while honoring open first-week guarantees.

These changes use the existing markers, leases, and queue bindings. Reverting the source restores
the former scheduling behavior. Age-parked debt remains available to the existing unpark path.
