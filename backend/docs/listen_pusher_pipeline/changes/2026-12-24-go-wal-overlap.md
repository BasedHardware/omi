# Regrouped phone audio in Go Batch (SCA-10803)

A phone can resend the same samples in a different file group. Workerd checks unbound iOS and Android
uploads before staging while it holds the owner's privacy and upload locks. This keeps stored audio
inside the worker. A one-second clock tolerance guides the search. Only a unique, nonconstant PCM anchor
and exact sample comparisons can prove a shared interval.

The prior piece must have the same owner, device, source, lock state, privacy generation and engine epoch.
Workerd reads the exact object generation, checks its content key and verifies the conversation binding
in Firestore. SQL checks the binding and generation again at commit. Missing evidence keeps the incoming
audio. Privacy refusals still take precedence. The comparison has a three-second budget and considers
up to 16 nearby pieces per input. Multipart requests, uploads without a content receipt, server-held
backfills, named recordings and untrusted capture times keep their existing admission path.

The [original handle](../live-listen.md#regrouped-phone-uploads) tracks every contributing piece.
A fully covered upload can still be processing. Only new samples need new work and usage accounting.
Set `BATCH_GO_WAL_OVERLAP_ENABLED=off` on backend-sync to stop new comparisons. Unset defaults to on.
Compare `omi_go_batch_wal_trimmed_minutes_total` and the audit's fully covered piece count over a
comparable two-hour window after deployment. Check missing and failed uploads alongside them.
No historical transcript or usage record changes.
