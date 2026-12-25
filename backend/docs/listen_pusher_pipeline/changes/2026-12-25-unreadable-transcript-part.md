# Keep transcript parts until a merge may delete them, and contain an unreadable part

A long transcript is stored in [parts below its conversation](2026-12-01-v3-multipart-retirement.md).

**Merge cleanup.** A manual merge deletes each source under a claim, checked in the transaction that deletes the
source. The parts now go in that same transaction. A refused claim keeps the whole transcript, and a process that
stops right after the commit leaves no part behind. Deletes by the owner still clear the parts first and sweep them
again. A retried cleanup and the account export no longer decode a source that is already on its way out.

**Lists and pending summaries.** A conversation whose manifest or part is missing or invalid is left out of list
pages, as one whose transcript object is gone already is, and skipped by the pending summary scan. It keeps its
summary debt. Each case records `omi_fallback_total` with `multipart_transcript` to `row_omitted`, or
`pending_summary` to `row_skipped`. A failed Firestore read still fails the page, so that it is retried. Reading,
editing, merging or exporting the conversation itself still fails.

No flag or data rewrite is needed. See `tests/unit/test_unreadable_transcript_part.py`,
`tests/unit/test_delete_conversation_cascade.py` and
`tests/integration/test_unreadable_transcript_part_firestore.py`.
