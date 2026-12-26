# Covered owners get their Go-held audio back

A plan save by an app refresh stored a paid plan without asking workerd to release the owner's
held chunks, and the later webhook saw an owner already paid. The request is now written in the
plan's own transaction, for grants too. Owners at risk are reviewed every six hours, and chunks
that already expired are released while their audio is stored.

Contract: [paid-plan release](../entitlement-and-caps.md#paid-plan-release-of-parked-go-chunks).
Deploy workerd before backend. `BATCH_GO_COVER_RELEASE_ENABLED=false` stops it.
`scripts/go_paid_release_backfill.py` is gone; the review covers owners who already paid.

Tests: `test_go_paid_release.py`, `test_go_paid_release_webhooks.py`, `cover_test.go`,
`TestReleasedDeviceUploadReachesAConversation`.
