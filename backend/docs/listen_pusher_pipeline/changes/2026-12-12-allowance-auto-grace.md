# Automatic two-day grace for parked audio after a declined charge

At the allowance-hold controller's owner check, an owner with parked units whose plan in effect is free and used up this month, and who has no credit from support on record, gets a support-credit grant (`auto_grace`: 48 h of audio, expires after 2 days). Since 2026-12-13 only an owner whose card charge was declined qualifies (see the last section). The grant changes the owner's generation, so the same check re-offers the parked units and admission meters the credit like a support credit; live and sync audio are transcribed on the server until it expires.

One grace per account, never renewed: when it ends the allowance answer is `on_device` again and the app moves the owner to the phone. Audio that still reaches the server after that is parked and shows in the Home waiting rows. Parked stock is released at 5000 units an hour across owners (an owner with 200 units or fewer never waits), and one owner charges that limit at most 6000 units. `BATCH_ALLOWANCE_AUTO_GRACE_ENABLED=off` stops new grants; `omi_batch_allowance_auto_grace_total{outcome}` counts `granted`, `deferred` and `failed`.

This spends server transcription on free accounts, which the 2026-12-01 policy (runbook `batch-allowance-parking.md`) did not. Nik decided it on 2026-12-12 (two days on the server, then on-device) and limited it on 2026-12-13 to declined charges.

Code: `utils/batch_pipeline/allowance_grace.py`, `database/allowance_grace.py`. Tests: `test_batch_allowance_grace.py`.

## Who gets it (2026-12-13)

Nik, 2026-12-13 00:54Z: "7 days trial => 2 days grace period => auto-switch to freemium", "grace period is only for those whose charge is declined". The grant is written only while Stripe reports a declined card charge that can still be paid for the owner's stored subscription (`utils/billing_recovery.payment_issue_from_stripe`, the Home payment row's rule: first charge after a trial, or a renewal). An owner who never subscribed, who cancelled, or who bills through Play gets none; their parked audio stays parked and shows as waiting rows. Two read-only Stripe GETs per candidate owner check, after every cheaper check passed.
