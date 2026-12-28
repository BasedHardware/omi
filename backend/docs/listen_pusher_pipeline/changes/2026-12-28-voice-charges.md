# One charge for each voice upload, and one saved question

**The charge has an id.** The daily voice time of a person is a sorted set in Redis (`utils/voice_duration_limiter.py`). Each
charge now carries the id its caller made, and `settle_reserved_duration(uid, charge_id, actual_ms)` sets that charge to what was
used, at its own time. Zero removes it. Before, a refund was a second, negative entry with a later time. All four voice routes use
it. Old entries stay readable, and they leave after a day.

**The words and the saving of a question are apart.** `recognized` tells the route that the words are there, so an error while the
question is saved or answered is `stt_upstream_error` and no longer an outcome of the recognition. A question is saved under its
own id (`document_id`), and one more try after an error finds it when the first one was saved after all.

**Each upload has its own scratch file.** `retrieve_file_paths` puts a random part before the name.

No flag, setting or wire change. Tests: [charges](../../../tests/unit/test_voice_duration_limiter.py),
[saving](../../../tests/unit/test_voice_message_lead_agent.py), [files](../../../tests/unit/test_voice_message_syncing_cleanup.py).
