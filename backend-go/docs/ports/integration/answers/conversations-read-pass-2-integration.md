# Conversations read Pass 2

[Request](../../conversations-read/requests/pass-2-integration.md)

The conversations draft is in the generated `apid` mount list and its parity factory is registered in `parityd`. Lanecheck permits recording an explicit null outcome and dropping an unrecorded candidate. Recorded outcomes and the manifest floor stay protected.

`conversationviews.Store` implements `folders.Views`. The folders mount can inject that store once the folder list and successful move cases pass with the real wiring. Folder windows above the adapter's limit or offset of 500 still need a parity-compatible path.

For list, extend the fenced child scan to return each projected row's snapshot update time. Read the fields needed to render and decrypt directly from that snapshot, with the conversation tombstone lookup in the same fenced transaction. Test a concurrent row update, tombstoned rows and protected fields before replacing the parent reread.

For count, a visibility aggregate requires a way to exclude separately stored tombstones. Keep the bounded scan and Python routing until the storage owner can prove the count includes the same visible set during deletion. The measured Pass 2 result from the lane was 36/51. Keep the read-cost gate in place.
