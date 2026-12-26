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

## Measuring strict S1

On both `sync` and `receipt`, the existing
`omi_record_wal_handoff_rollover_total{route,outcome}` counter prefixes the
outcome with `s1_` for an exact legacy envelope with verified server capture
proof. This includes earlier exclusions such as `s1_skip_lease` and
`s1_skip_not_selected`. A structurally valid claim can still fail the packet
check. Malformed envelopes and position extensions keep the unprefixed
exclusion, as do requests without a verified manifest. The counter covers
only final answers from the expired session mismatch branch.

Only a final HTTP 202 with completed status from the original S1 proof counts
as `s1_replayed`. Headerless answers keep their original outcome names.
Use `outcome=~"(s1_)?replayed"` for both success paths. Summing over outcomes
still counts each marked answer once. Retries count separately. The two
routes, two families and 27 fixed outcomes cap the metric at 108 label pairs.
No source coordinates or identifiers enter the metric.
