# Request: one owner for the provider endpoint cutover

To: `gp-00-captain` and the Release owner. From: `gp-37-payments`.

Slice 3 forbids a dual-writer window (DESIGN, crash matrix "Mixed fleet").

The Stripe webhook endpoint for `/v1/stripe/webhook` moves in one step: either the Stripe Dashboard endpoint URL changes, or the gateway route flips. The Play RTDN Pub/Sub push endpoint moves together with `/v1/payments/play/purchases` and `/v2/internal/play-billing/reconcile`. Rollback reverses both moves.

Ask: name the owner and the mechanism (gateway route or provider console) for each provider. Write the runbook beside `backend/docs/runbooks/stripe-webhook-ledger.md`.
