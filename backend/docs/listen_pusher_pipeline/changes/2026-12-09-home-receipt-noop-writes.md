# Known-dirty Home receipts and replayed projection acknowledgements

Every conversation write passes the Firestore Commit hook (`database/home_feed_writer.py`), which upserts
`users/{uid}/episode_links/{cid}` with `home_dirty=true`. Only Home preparation clears that receipt. Until a
user prepares Home again, every later write rewrote the same `true` and was billed as an `UPDATE_NOOP`.
On 2026-12-09 this accounted for most of the no-op writes attributed to `conversations_v3:execute`,
`sync_assignment:run`, `server_batch_audio:note_server_batch_audio` and `conversations_v3:mark_pending`.

Those writers already read the conversation inside their transaction. When the stored row carries a
hook-generated `home_source_version` that differs from `home_prepared_source_version`, the receipt is
still dirty, so the writer records a hint keyed by the Firestore transaction attempt id. The Commit hook then
leaves that receipt out of the Commit. The conversation write, its new Home version and the
`home_feed_control` invalidation are unchanged. A retried attempt has a new id and must prove the receipt
again from its own reads. Deletes and tombstones always keep their receipt.

A replayed batch projection `acknowledge` now skips its result and job updates when the stored rows already
equal the patch. The row is already completed and its delivery stamp does not change.

Kill switch: `HOME_RECEIPT_KNOWN_DIRTY_SKIP` (default on). Set it to `false` to restore the unconditional
receipt upsert. No wire, payload or lifecycle contract changes. See the
[lifecycle clocks and reconnection contract](../../listen_pusher_pipeline.mdx).
