# Retry Home projection past an oversized dependency

A pending recording can load a settled neighbour whose derived document exceeds the Firestore
limit. The recording itself can be small. Repeated retries selected it forever and delayed later
recordings. The [builder runbook](../../runbooks/conversations-v3.md) describes the two hold types.

With the existing head and size switches enabled, a single pending seed that repeatedly loads
the named oversized derived row through its stored graph can take a **head hold**. Other roots,
an unverified path, incomplete sources or conflicting time evidence leave the owner parked.
No claim or pending marker is cleared by the hold. The existing overlap fence brings the head
back for a late copy. Direct size quarantines keep their existing owner notification.

Count new decisions under `omi_conversations_v3_set_aside_total{reason="oversize_dependency"}`.
Check later committed work separately. To roll back, revert the change or disable the existing
head switch, which also suspends budget and deleted-target holds.

The synthetic [regression](../../../tests/unit/test_conversations_v3_size_retry.py) exercises the
real loader and lease updates with a simulated document rejection. Live reach is unknown.
