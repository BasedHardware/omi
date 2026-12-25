DESIGN: Memory review detail

## Reads and writes

Only `GET /v3/memories/review-queue/{review_id}` belongs in the D4 read-only
allowlist. See `backend/routers/memories.py` and `backend/database/review_queue.py`
at main revision `a4d6bca7aa`. The queue list can repair rows and advance a
persistent cursor. It and all mutations remain on Python.

The adapter reads the owner's deletion marker, review row and at most one
canonical memory item in a fenced Firestore transaction. It never persists a
projection. The shared limiter counts requests under `memories:review`
per UID (120 per hour, allow on outage).

## Implicit state

Missing rows return 404. Legacy rows default to the path ID and pending
status. Canonical rows require an explicit pending or pending_review status
before source validation. Closed rows retain their status with candidate
details and permitted uses removed. A missing, invalid or stale source
tombstones the response only. Go additionally rejects mismatched embedded
owner or memory IDs and invalid document paths.

## Crash and race table

| Event | Result |
| --- | --- |
| Owner deletion | The fence refuses reads for a deleting owner. |
| Source changes during lookup | Read the review and source in one snapshot. Rebuild the projection on transaction retry. |
| Response interrupted | No review state changes. A retry reads a fresh snapshot. |
