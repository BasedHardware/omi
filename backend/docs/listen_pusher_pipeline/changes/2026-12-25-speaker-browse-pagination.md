# Speaker browsing after a deletion marker timeout

When a marker check times out after an eligible match on an earlier page,
`POST /v1/conversations/search` can return an empty page with HTTP 200 and
`X-Omi-List-Truncated: true`. Both page numbers equal the requested page.
Earlier matches stay on their own pages and skipped locks stay intact.

A marker timeout before any eligible match and a non-timeout verification
failure still return a retryable 503. No flag or budget change is needed.
The [route tests](../../../tests/unit/test_paid_speaker_browse_recovery.py)
cover both the user's own voice and a named speaker.
