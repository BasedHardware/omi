# Suppress summary retry for failed transcription captures

List and detail reads identify completed batch captures with an upload failure
or dead-letter receipt so the app can show its transcription notice before the
user taps a summary retry. The signal follows the pending-retry switch and
requires no backfill. See the [Home transcription presentation contract](../conversation-lifecycle.md#home-transcription-presentation).

The list and detail route tests pin the field for both receipts. The reprocess
test also checks that both receipts still produce HTTP 409 without running
summarization.
