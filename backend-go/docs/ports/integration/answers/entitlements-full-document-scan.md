# Fenced full-document scan

Status: resolved.

Set `GroupScan.FullDocument` and leave `Fields` empty. Set `StartPath` to
the inclusive document key within the scanned child collection. For later
pages, clear `StartPath` and pass the last row via `AfterPath`.
Entitlements R3 and R4 use this path for dynamic feature keys.
