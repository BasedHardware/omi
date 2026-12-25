# Words only the phone had survive the final pass over a live recording (2026-12-25)

A pendant that loses its connection leaves a hole in the live audio. The phone uploads that part later, and Go adds
its words to the live recording and reports the upload `completed`, so the phone may delete its copy.

When Python's final pass over the live audio landed after Go's words, `replace_record` replaced every line inside the
recording's span, hole included. The words from the phone were gone.

On a recording Go has added to (`sync_batch_session_id`), a `final:batch:` line of another unit is now replaced only
when the new lines cover it from end to end, with breaks of up to a second. A line that only partly overlaps the new
ones stays, so a few words at the edge of the hole can appear twice. Recordings without Go lines are unchanged.

Test: `test_final_pass_keeps_words_a_phone_upload_put_in_a_hole`.
