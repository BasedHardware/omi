# Request: turn the Python Stripe event ledger on before any Go webhook

To: `gp-00-captain` (Release owner for the flag). From: `gp-37-payments`.

`BILLING_WEBHOOK_LEDGER_ENABLED` defaults off (`backend/utils/billing_flags.py:11-12` at `a09850cd62d`). With it off, every Stripe redelivery runs `_handle_stripe_event` again (`backend/utils/stripe_webhook_ledger.py:43-45`).

The Go webhook (Slice 3) always claims `stripe_webhook_events/{sha256(event.id)}` first (DESIGN I2). If Python is still off during a rollback or split route, Python and Go do not share duplicate suppression.

Ask:
1. Ramp the Python ledger to `true` in production before Slice 3 starts.
2. Measure `record_outcome` labels `claim_error`, `busy` and `finish_error` (`backend/utils/observability/billing_ledger.py`) for 7 days.

Done when the flag is serving `true` with a `SERVING:` receipt, and 7 days show `claim_error + finish_error` under 0.1 % of claims.

Owner of the ramp: Release. Rollback: set it back to `false`; receipts are inert when the flag is off.
