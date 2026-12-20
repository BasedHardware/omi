## SCA-6215 · Stop minute-by-minute inventory scans on overflow

Strict [record admission](../record-admission.md) and partial discovery scan both chunk
buckets and may read a custody manifest for each raw pack. With no listing deadline,
a count overflow cannot be fixed by immediately repeating the same scan. Keep the
row pending and retry after 60 seconds for the first ten minutes, five minutes
until age one hour, then fifteen minutes. Seal wakes still take precedence.

Set `RECORD_DRAIN_INVENTORY_BACKOFF=off` on backend-integration to restore the
minute retry for overflow alone. Existing deferrals expire within fifteen minutes.
The broader failure backoff switch also wins. No change to retention, completeness
checks, transient errors or normal hourly partial polling.
