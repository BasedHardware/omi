# Retry works when a recording never got its close

`utils/conversations/recording_retry.py`: a missing `record_audio_closed` no longer blocks Retry once the live session's own lease (`lease_expires_at`) ran out more than a day ago. By then no listen session can still hold frames. The last words don't count as the end, because a silent recording can stay open long after them. Received live audio still blocks Retry, as does an active record without a lease.

The finalizer covers new recordings of this kind after its 10-minute wait (#30217). This covers the ones that had already failed.
