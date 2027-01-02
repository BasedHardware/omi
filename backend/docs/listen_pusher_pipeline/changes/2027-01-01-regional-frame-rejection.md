# Listen retains regional originals when frame validation fails

A frozen frame table can fail every retry until Listen's memory hold expires.
For authorized captures on a reserved regional route, Python Listen now writes
and verifies the immutable original before validating the table. The existing
writer applies encryption, owner and deletion checks. Retries reuse the pinned
bucket and content identity even if new traffic moves back to private storage.
Private framed writes still validate first because readers can list bare private media.

A rejected table leaves the route pending with its original and no manifest.
The [durable outbox](../audio-custody-and-playback.md#durable-audio-outbox-default-on)
still requires both verified generations for a receipt. Listen sends no audio ACK.
Regional playback and recovery read published receipts only. A pending route
blocks merge even after the hold expires. Expiry still reports the pack as
unacknowledged. Storage failure can still prevent retention.

## Rollout and verification

This takes effect on deployment of the Python writer under existing regional
routing. No flag, traffic, retry deadline or wire format changes. This PR
does not deploy the change or restore previously missing media.

The [regional route tests](../../../tests/unit/test_raw_live_regional_route.py)
reproduced an empty bucket after expiry before the fix. All ten cases passed
locally with synthetic storage and Firestore. They check exact retained bytes
under standard and enhanced protection, routing rollback, duplicate retries,
ACK and discovery suppression, merge blocking, deletion refusal and valid readback.
