# Automatic grace for a free owner's parked audio (not merged: waits for Nik's decision)

At the allowance-hold controller's owner check, an owner with parked units whose plan in effect is free and used up this month, and who has no credit from support on record, gets a support-credit grant (`auto_grace`: 72 h of audio, expires after 3 days). This covers a trial that could not be charged, a cancelled plan past its period and the free plan's month, because all three resolve to the free plan. The grant changes the owner's generation, so the same check re-offers the parked units and admission meters the credit like a support credit; live and sync audio are transcribed on the server until it expires.

One grace at a time: when it ends the app moves the owner to the phone, and audio that still reaches the server (a phone that cannot transcribe, a pendant's stored recordings) is parked for at most 4 days before the next grace transcribes it. Parked stock is released at 5000 units an hour across owners (an owner with 200 units or fewer never waits), and one owner charges that limit at most 9000 units. `BATCH_ALLOWANCE_AUTO_GRACE_ENABLED=off` stops new grants; `omi_batch_allowance_auto_grace_total{outcome}` counts `granted`, `deferred` and `failed`.

This spends server transcription on free accounts, against the 2026-12-01 policy that over-allowance audio stays parked until the owner chooses to process it (runbook `batch-allowance-parking.md`). It must not merge with the switch on by default without that decision.

Code: `utils/batch_pipeline/allowance_grace.py`, `database/allowance_grace.py`. Tests: `test_batch_allowance_grace.py`.
