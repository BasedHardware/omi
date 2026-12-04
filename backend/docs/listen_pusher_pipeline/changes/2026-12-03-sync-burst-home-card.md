# Keep a delayed sync talk on one Home card

A sync transcript can grow while the owner’s builder holds its lease. At the first automatic lock, the transaction compares each contributing device-sync recording’s speech landing stamp and content revision with the snapshot used to plan the card. A difference takes the existing source-change retry path. The next pass can outline the whole recording before publishing its first finished card.

A second file can also arrive after the first card committed. Within the same planned conversation, a published card may take trailing sync speech in either of these cases.

- The recordings share an owner-bound original-file HMAC, or every original in one device upload carried the same explicit estimated clock run. A future clock recovery proves relative placement within its own file. Capture time stays untrusted.
- The recordings share a device clock, source and lock setting. The next file’s first speech starts within two seconds after the preceding speech edge, and its transcript landed at least five minutes after the speech. Subsequent turns on that recording may bridge the usual five-minute pause.

The builder checks every contributing recording on the published card. An intervening card or tombstone, a manual End, a spent late rewrite, or the two-hour cap stops the extension. The existing size and playback-claim checks still run. The projected recording keeps its own receipt-part ID and sync clock partition through replay. The extra file and run fields describe relative placement for Home.

Set `CONVERSATIONS_V3_SETTLE_ON_LANDING=off` to stop the first-lock landing check. The source fence now also covers the clock, trust, source, device, live-target and receipt-provenance fields, with or without that switch: only a code rollback restores the previous fence. Set `CONVERSATIONS_V3_ABSORB_LATE_SPEECH=off` to disable late absorption and the new receipt provenance stamps. Neither switch rewrites published cards.

The synthetic scenario `late_receipt_sibling` checks the Home route before and after the second part arrives. The strict transaction regression in `tests/unit/test_conversations_v3_sync_burst.py` injects the speech write between a builder’s load and commit.
