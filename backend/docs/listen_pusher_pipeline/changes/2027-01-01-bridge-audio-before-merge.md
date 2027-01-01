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

Go recordings redirected by a previous manual merge carry a different proof. The
Go binding, transfer destination and job must match the survivor and its creator.
An automatic bridge with an empty or invalidated receipt still fails admission.

At transfer, the target takes over the donor list and the donor redirects advance
one revision. The recorded copy now reaches the target through the survivor.
Source cleanup follows the transferred redirect and leaves the donor alone.
For a Go recording, the old card also keeps listing it until the card is removed.
If the worker stops and the owner deletes the result first, that listing protects
late originals that name only the recording. The [emulator tests](../../../tests/integration/test_merge_own_audio_firestore.py)
exercise both deletion orders. A sync worker that loses its receipt update to transfer follows the new
redirect and copies there. Deleting the merged conversation still covers the
retained donors. This costs a donor tombstone read and redirect write at transfer
and retains donor storage until the owning conversation is erased.

This check runs independently of the Listen drain receipt. Deploy the Python worker and
admission path and sync workers together. A worker without this check cannot validate the pins.
[Regression tests](../../../tests/unit/test_listen_merge_writers.py) cover both buckets.
