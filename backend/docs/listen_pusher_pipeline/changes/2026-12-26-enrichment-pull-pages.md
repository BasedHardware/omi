# Continue enrichment pulls past unavailable rows

A [Firestore enrichment](../sync-and-recovery.md) pull now advances by due time
and document ID when the first page contains leased, dormant or retired work.
Each pull scans at most ten pages of up to 100 rows and attempts at most
`4 * requested + 100` distinct claims. The existing claim transaction still
decides eligibility. Push delivery and scheduled sweeps are unchanged.

The [outbox conformance cases](../../../tests/integration/test_outbox_conformance.py)
cover busy and retired prefixes and a request for 125 claims. This change
needs no flag or data migration.
