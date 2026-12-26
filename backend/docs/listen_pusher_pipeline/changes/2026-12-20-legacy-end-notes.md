## Withhold notes from manual End rows until speech lands

Older live-only End rows could stay completed forever because they had no pending work to sweep.
Detail and list reads now withhold their notes when stored speech is unreadable. Compact Home cards
use the End marker without fetching transcripts and follow the normal processing age limit.
The first stored landing invalidates old notes and schedules regeneration on the same conversation.

This read repair applies to existing rows independently of the experiment. Disabling
`end_open_conversation` stops new End records. Reverting this change restores the old projection.
Coverage lives in `test_home_feed.py` and `test_conversations_v3_context.py`. Pipeline Lab exercises
late arrival in `end_before_stored_text_live_words` and `end_stored_text_in_pieces_live_words`.
