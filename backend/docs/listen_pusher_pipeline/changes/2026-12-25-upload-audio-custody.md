# Uploads that lost their audio or their retry

- A data-protection change (`migration_status`, or a `purging` privacy document) ends by itself, but uploads
  got the 409 that makes a phone park a file for good. `BatchPrivacyBlocked.passing` marks that state and the
  upload routes answer their usual retryable 503. A deletion, an unsupported protection level, a changed
  generation or cloud sync off still answers 409. The Go intake follows the same rule.
- Storage answering 401 or 403 while a batch unit's playback audio is saved is now retried within the existing
  24 hour bound. Before, the receipt closed at once and the staged copy was erased a day later.

No flags, indexes or backfills.
