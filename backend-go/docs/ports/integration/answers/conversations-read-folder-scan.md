# Folder scan

[Request](../../conversations-read/requests/folder-scan.md)

Use `DocumentIDDescending: true` and an `Offset` from 0 through 500. The limit stays 1–500. Offset and cursor paging are mutually exclusive. Budget skipped rows plus returned rows, the fence read and up to one tombstone lookup per returned row. Keep the folder route on Python until the caller handles windows outside these bounds with equivalent behavior.
