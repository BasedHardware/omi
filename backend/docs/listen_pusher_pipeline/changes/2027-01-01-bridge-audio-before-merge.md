# Require bridge audio before manual merge

A completed conversation can still be receiving audio from a sync or smart-merge donor.
The [manual merge](../conversation-lifecycle.md#manual-merge-and-live-audio) could list the
survivor before the copy arrived, then erase the donor during source cleanup.

Admission now reads each distinct donor listed in each source's `sync_merged_from` in the
claim transaction. The donor must be a redirect with a current `sync_bridge_cleaned_revision`
and `sync_bridge_audio_target` naming that source. Without proof the endpoint returns 409
and leaves both conversations available. Retry after bridge completion. A missing donor or
a null target stays unconfirmed, including historical rows with no copy recorded.
Retained native WAL lineages move with the merge under their own publication checks.

The job pins each donor's Firestore update time. The transaction that transfers corrections
reads the same receipts again and compares the full set and versions before authorizing
cleanup. A late copy can clear and restore its target without changing the content revision.
That still changes the update time and rolls back the provisional merge. An older job with
donors and no pins must also restart if it has yet to transfer corrections.

This check runs independently of the Listen drain receipt. Deploy the Python worker and
admission path together. A worker without this check cannot validate the pins.
[Regression tests](../../../tests/unit/test_listen_merge_writers.py) cover both buckets.
