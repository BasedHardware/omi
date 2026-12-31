# Frame-request pixel retention

Frame pixels use two physically separate storage tiers. `BUCKET_FRAME_REQUESTS_TEMPORARY`
has a six-day `Delete` lifecycle rule and soft delete disabled, so scheduler
downtime cannot retain unattached pixels for seven days. `BUCKET_FRAME_REQUESTS`
has no object-expiration rule: conversation-attached objects are permanent for
the lifetime of their conversation. Attachment first reserves a permanent
cleanup receipt, copies the temporary object into the permanent bucket, and
then atomically changes the conversation photo and request metadata to the
permanent storage ID. A retryable receipt removes the displaced temporary copy.

Requested/claimed/uploaded rows are pruned by the device polling path itself:
`list_pending_frame_requests` and `list_recoverable_frame_requests` call
`prune_expired_frame_requests` inline, and the temporary bucket's six-day
lifecycle rule is the backstop for any unattached pixel. An uploaded request
without a conversation remains temporary. Retired JIT
vision consumers no longer read or promote these pixels; existing frame-request
metadata and objects stay subject to the retention, export, and account-deletion
paths below. Reading a retained request never extends its expiry.

Completed desktop conversations persist a metadata-only keyframe outbox intent
independently of rollout availability. Finalization, later screen sync, and the
hourly recovery worker can reconcile it. Selection queries the exact device,
account generation, and conversation time window newest-first, requires the
Mac's fail-closed Rewind-exclusion attestation, and uses the authoritative local
screenshot ID. Upload decoding strips metadata and canonicalizes JPEG/PNG/WebP
to a bounded JPEG before storage or vision. The existing desktop recovery loop
uploads and promotes the winner; missing/aged local captures terminalize as
pruned without blocking the text conversation.

The independent maintenance service in `services/frame_request_retention.py`
continues bounded cleanup when no device request arrives. Its hourly Scheduler
target and Cloud Run job are declared only for development with lifecycle
`planned`; the development workflow is manually dispatched and the job remains
inactive until explicitly released. Production has no runtime job or deploy
workflow path. Promotion retries use the request ID's deterministic permanent
object name and clear a copied object on definitive attach rejection. The
promotion reservation transaction reads the request row and
conversation-deletion tombstone before it permits a copy. If a copy reservation
wins that race, conversation cleanup preserves the uploaded request row while
either its permanent-copy or temporary-cleanup receipt is pending. This keeps
the existing promotion endpoint available as the retry consumer even after
conversation metadata is deleted.

Conversation deletion includes the deterministic permanent destination for
uploaded rows, persists its deletion outbox, and drains objects before removing
conversation metadata. If a copy finishes after that drain, attachment rejects
the deleted conversation. The deletion pass acknowledges its object outbox but
preserves an existing `promotion_copy` receipt, keeping the uploaded request
row available for the existing promotion endpoint to retry cleanup. The
promotion request deletes both objects and only then acknowledges their
receipts. A delete failure returns 503 with the
receipts and request row intact. Retrying that same promotion request sees the
tombstone, idempotently deletes and acknowledges the pending objects, and
removes the retained request row; account deletion is not needed for this
interleaving. The independent maintenance worker scans bounded per-user pages
and drains these receipts even when no device request arrives; its scheduler
and deployment path are development-only and planned. Account deletion remains
the exhaustive fallback: it enumerates all queue pages, deletion outbox entries,
and photo subcollections before deleting opaque objects. An attached permanent
object is never selected by temporary-request cleanup.

Deployment evidence must include both exact bucket names, the permanent
bucket's absence of an object-expiration lifecycle rule, the temporary bucket's
six-day delete rule and zero-second soft-delete policy, and both runtime env
bindings. This source tree does not mutate GCP.

Run the source-only check with `python backend/scripts/validate_frame_request_bucket_contract.py
--source-only --runtime-env backend/deploy/runtime_env.yaml --contract
backend/deploy/frame-request-bucket-contract.json`. The
desktop `device_id` is an owner-scoped routing and recovery identifier, not a
standalone credential: Firebase authentication, account generation, and exact
device matching remain authoritative. The current product does not claim
cryptographic device authentication; strengthening that boundary is a separate
security decision.

User exports include frame-request metadata, durable vision/keyframe receipts,
and explicit conversation-photo manifests. When the dedicated object is
readable, the manifest carries `bytes_base64`. If the temporary-bucket
lifecycle has removed an object for a terminal frame request, the export
preserves its metadata and reports `bytes_available: false` with
`bytes_unavailable_reason: object_not_found`. Transient storage errors still
fail the export so a temporary outage does not become a successful partial
archive.
