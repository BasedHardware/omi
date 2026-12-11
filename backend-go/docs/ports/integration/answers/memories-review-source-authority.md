# Review source authority

[Request](../../memories/requests/review-source-authority.md)

Status: open

Decode the full persisted source against the Python item contract before deriving the projection. Read the queue row and referenced source in one `docstore.FencedRead`. Refuse invalid source items and preserve the Python outcomes for missing and stale sources.

Count the deletion marker as one real Firestore read, including a miss. A one-read Python path with one additional Go marker read therefore costs two. A two-read path with the marker costs three. Keep raw recorder counts and the standard cost comparison. Where a case exceeds the gate, record the measured delta and seek a case-specific custody departure before promotion.
