# Conversation reads

- [Design directory](../../conversations-read/requests/design-directory.md). Archcheck resolves the registered package to `conversations-read/DESIGN.md`.
- [Folder scan](../../conversations-read/requests/folder-scan.md). Use `DocumentIDDescending: true` and an `Offset` from 0 through 500. The limit stays 1–500. Offset and cursor paging are mutually exclusive. Budget skipped rows plus returned rows, the fence read and up to one tombstone lookup per returned row. Keep the folder route on Python until the caller handles windows outside these bounds with equivalent behavior.
- [Folder wiring](../../conversations-read/requests/folders-view-wiring.md). Replace the placeholder only once the adapter implements both view methods and the mounted list and successful move cases pass.
- [Transcript search](../../conversations-read/requests/transcript-search.md). Keep search on Python until an adapter can query the serving index and reauthorize each hit under the deletion fence against its current document. Treat index results as candidate IDs and segment references.
