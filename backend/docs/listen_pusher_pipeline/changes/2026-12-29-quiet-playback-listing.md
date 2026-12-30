# List saved audio without rebuilding old conversations

The Go session saver still stores chunks through [sync storage](../sync-and-recovery.md#sync-storage-round-trips).
When the last words became ready more than a day ago, or no readiness stamp exists, only the recording's
`audio_files` and existing cards' `audio_files` and `recording_pieces` can change during listing. The saver uses
the planner's playback calculation on stored claims. It never queues a builder or a repair for these listings.
A save retries a card that changed or failed, even if the recording's list already matches. A recording without claims keeps
its list for a later ordinary build. Recent words keep the usual builder wake.

`GO_SESSION_AUDIO_QUIET_LISTING_ENABLED` defaults on. Set it to false on the saver and backend to keep storing
old sound without listing it. Existing lists stay in place. The counters `omi_go_session_audio_quiet_listings_total`
and `omi_go_session_audio_cards_total` group recording and card results by outcome. See
[the saver tests](../../../tests/unit/test_go_session_audio_listing.py) and
[the Home commit test](../../../tests/unit/test_home_feed_writer.py).
