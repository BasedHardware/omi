# Refused upload cleanup

Cleanup selects the generation created by the refused upload and retains both version preconditions.
This removes that generation from [versioned storage](../entitlement-and-caps.md#cap-held-live-audio-and-durable-redrive)
even after replacement. A newer upload at the same path stays live. No flag or client changes.

The [archive tests](../../../tests/unit/test_sync_ingest_archive.py) compare live and historical listings
after direct cleanup and cleanup from a deletion marker.
