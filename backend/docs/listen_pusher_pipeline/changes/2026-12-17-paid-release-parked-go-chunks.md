# Paying releases a free owner's parked Go chunks

F6: a free owner's Go session chunks parked at admission stayed parked after the owner paid,
and workerd failed them 6 days after staging. Saving a paid plan (Stripe or Google Play) now
asks workerd to release them through `ProcessHeld`, paced, keyed and retried out of band under
its own lease. Billing never fails on it and waits on at most one Firestore read and one
bounded write.
Contract: [paid-plan release of parked Go chunks](../entitlement-and-caps.md#paid-plan-release-of-parked-go-chunks).
No flag: the trigger is a no-op where the Go session transport is not configured. Deploy
workerd before backend; until then backend's call gets 404 and keeps the intent for retry.
Owners already paid before the deploy are released with `scripts/go_paid_release_backfill.py`
(dry run by default, `--apply` takes the webhook's path, one owner at a time).

Tests: `test_go_paid_release.py`, `test_go_paid_release_webhooks.py`, `test_play_billing.py`,
`TestReleasePaidPacesOnlyAPaidOwnerOnce`, `TestSessionPaidReleaseRouteReleasesOnlyAfterThePlanIsPaid`.
