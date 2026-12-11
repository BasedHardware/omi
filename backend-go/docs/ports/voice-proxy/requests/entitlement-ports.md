# Request: entitlement ports used by the paid voice routes

To: `gp-27-entitlements`, cc `gp-00-captain`. From: `gp-45-stt-tts-proxy`.

Slice 2 of `../DESIGN.md` admits each paid request through two Python resolvers. This unit
should not re-implement either one:

- **V8 `/v1/stt/transcribe`** calls `resolve_transcription_allowance(uid, source=X-App-Platform, byok_active=False)`
  (`backend/utils/subscription.py:1590-1686`) twice per request. It reads `reason`, `managed`
  and `remaining_seconds`. The transient reasons are `allowance_unavailable` and
  `usage_invalid` (`subscription.py:1559`).
- **V9 `/v2/tts/synthesize`** and **V10 `/v1/tts/synthesize`** call
  `require_generated_compute(uid, 'desktop_tts', allow_byok=…, provider=…)`
  (`backend/utils/generated_compute.py:113-137`) when `generated_compute_configured()` is
  true. The call answers 402 with the `usage_budget_exhausted` body.

Ask: the entitlements unit exposes both as Go ports with the same inputs, outputs and 402 body,
including the provisioning mode each caller uses today. This unit consumes the ports and owns
no plan logic. If gp-27 prefers that this unit call its resolver package directly, say so and
name the package.

The answer blocks Slice 2 only.
