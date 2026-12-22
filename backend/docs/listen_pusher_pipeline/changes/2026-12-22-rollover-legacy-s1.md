# Closed rollover replay with legacy S1 evidence (#29267)

The [native packet check](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff)
previously refused every upload carrying capture evidence, including a signed
multipart upload for which both bytes and source frames were provable.

Inside the existing Python enforce cohort, a complete legacy S1 envelope can now
replay the completed job on either upload route. Every file needs exact mono
Opus geometry and unique source coordinates on the same anchored packets
admitted by the committed raw-live slices. A sparse receipt must agree with
the source span and signed file digest. Position or ring extensions, partial
evidence, overlaps and contradictory archive data keep the conflict response.

The check uses the existing inventory, slot, time budget and final rechecks.
No alias, receipt, write, flag or deployment change is involved.
[HTTP regression tests](../../../tests/unit/test_record_wal_rollover_s1.py)
use synthetic files and in-memory stores.
