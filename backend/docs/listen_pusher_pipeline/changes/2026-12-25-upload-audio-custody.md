# Uploads that lost their audio or their retry

- A data-protection change (`migration_status`, or a `purging` privacy document) ends by itself, but uploads
  got the 409 that makes a phone park a file for good. `BatchPrivacyBlocked.passing` marks that state and the
  upload routes answer their usual retryable 503. A deletion, an unsupported protection level, a changed
  generation or cloud sync off still answers 409. The Go intake follows the same rule.
- Storage answering 401 or 403 while a batch unit's playback audio is saved is now retried within the existing
  24 hour bound. Before, the receipt closed at once and the staged copy was erased a day later.
- `POST /v2/sync-local-files/held-audio/commit` saved the phone's transcript and never the audio. With cloud
  sync on, the staged audio is now copied to the conversation before the units are superseded. Native record
  units are skipped, because the live lane already stores their audio. If storage fails, the units stay held
  and the phone commits again.

No flags, indexes or backfills. Recordings already replayed are not repaired.
