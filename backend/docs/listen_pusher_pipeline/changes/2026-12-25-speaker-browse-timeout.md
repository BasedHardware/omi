# Speaker browse after a marker timeout

A speaker search now counts verified, eligible matches before slicing the requested page. If a later deletion check times out after only earlier pages matched, the requested page is empty and carries `X-Omi-List-Truncated: true`. Pagination stops there. A timeout before any match or an incomplete marker response still returns a retryable 503.

This uses the existing search budget and truncation header. No flag or data migration is needed. The route regression in `backend/tests/unit/test_paid_speaker_browse_recovery.py` covers both owner and named speakers.
