# Retry an unreadable transcript

The [owner detail read](../conversation-lifecycle.md#oversized-conversations) distinguishes a failed
multipart verification from an ordinary read timeout. The phone keeps the available note or
transcript and can retry the read. With no local copy it offers retry and back. No flag or
storage change. See `test_detail_transcript_read_failure` and `transcript_unavailable_render_test.dart`.
