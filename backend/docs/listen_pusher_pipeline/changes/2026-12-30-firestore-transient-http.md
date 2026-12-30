# Firestore interruptions during conversation delivery

SCA-11771 maps Firestore cancellation, unavailability and deadline errors to the existing retry responses. The conversation builder, early naming, finalization, purge, quarantine recovery, enrichment and provider STT targets use the Cloud Tasks 409 response. User reads receive 503 with Retry-After unless the route already handles the failure.

There is no new retry loop, flag or deployment step. Revert the change to roll back. The offline route matrix lives in `tests/unit/test_firestore_transient_http.py`.
