# Covered owners get their Go-held audio back

A plan save by an app refresh stored a paid plan without asking workerd to release the owner's
held chunks, and the later webhook saw an owner already paid. The request is now written in the
plan's own transaction, for grants too. Owners at risk are reviewed every six hours, and chunks
that already expired are released while their audio is stored.
Contract: [paid-plan release](../entitlement-and-caps.md#paid-plan-release-of-parked-go-chunks).
Deploy workerd before backend. Prod starts with the review as a dry run.
`scripts/go_paid_release_backfill.py` is gone; the review covers owners who already paid.
A released recording is marked `go_batch_cover_released`, and "Your summary is ready" skips it.
