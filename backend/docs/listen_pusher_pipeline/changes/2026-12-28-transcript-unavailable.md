# Retry an unreadable transcript

The [owner detail read](../conversation-lifecycle.md#oversized-conversations) distinguishes a failed
multipart verification from an ordinary read timeout. The phone keeps the available note or
transcript and can retry the read. Links opt in to a read-only summary when the phone has no copy.
Clients that do not request the preview still receive only the error code. No flag or storage change.
See `test_detail_transcript_read_failure`, `TestDetailUnreadableMultipart` and
`transcript_unavailable_render_test.dart`.
