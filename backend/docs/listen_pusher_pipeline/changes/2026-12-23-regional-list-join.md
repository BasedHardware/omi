# Regional raw-live inventory uses one listing instead of one read per object

`utils/other/raw_live_source.py` and the Go audio merge worker reloaded every regional pack, and
then its manifest, to learn facts one listing already returns. Above 12 committed receipts they
now list each prefix once and join it to the receipts on path, generation and sha256.

The receipts still decide what is published. The listing cannot add a pack or drop one. A receipt
without an exact match, and every receipt after a failed listing, takes the previous read.

`RAW_LIVE_REGIONAL_LIST_JOIN_ENABLED=false` restores the previous path. See the
[runbook](../../runbooks/private-sync-inventory-manifest-reuse.md#sca-10534-regional-listing-join)
for the readback queries.
