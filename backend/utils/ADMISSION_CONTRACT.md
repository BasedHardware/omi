# Managed transcription admission

Only `utils/subscription.py` translates stored facts into a call to
`cloud_admission.admit_cloud`. The gate receives the clock as Unix seconds.
It cannot query storage, Stripe, flags, usage buckets or a calendar.

## Default policy and shadow coverage

`CLOUD_ADMISSION_GATE_ENABLED` defaults to false in code and deployment.
Only an explicit `true` enforces the policy below. When off, Basic retains
monthly credits, including usage validation and support grants after the
plan runs out. Sync keeps its read lever, conditional recheck and lock
decision. Batch may park an exhausted upload and Listen uses monthly credits.

`omi_cloud_admission_shadow_total{reason}` counts allowance resolutions,
including repeated checks. It does not count unique uploads or accounts.
`plan_allowance_exhausted` and `subscription_inactive` predict definitive
refusals. Keep `admitted`, `usage_invalid`, `allowance_unavailable` and
`unknown` separate. The shadow uses only existing reads. A cached or supplied
Basic subscription without grant evidence, or a grant requiring earlier
months, contributes to `unknown`. Review that share before extrapolating.
Reviewers and the release probe bypass the gate.

`omi_sync_phone_first_uploads_total{plan,header}` counts sync uploads that reach
the allowance decision, with the gate on or off, from the allowance already
resolved. `plan="basic"` present / (present + absent) is the share of Free uploads
a percentage rollout can refuse. It counts uploads, not accounts, and retries count again.

## Funding when enabled

Sync returns 429 `cloud_admission_refused` with `Retry-After: 14400` (four hours)
on definitive refusals without the phone-first header. This bounds the wait
after an upgrade on older clients.

- A valid paid subscription funds transcription within its plan limits.
  Stripe's seven-day trial is currently stored as active paid access.
  A stored trialing status selects TRIAL.
- An active stored paid plan without scheduled cancellation keeps its paid
  limits when its period end is missing or less than 24 hours past.
  The exclusive cutoff applies once an end is known. `paid_renewal_grace`
  uses the paid cap, including Plus usage, before Free pairing checks.
  Percentage sync accepts this answer directly. At Basic exhaustion, all monthly
  allowance callers check the same percentage cohort without requiring a
  phone-first upload. Python batch (including fresh Parakeet retries), Listen
  refresh and Go held-audio cover reuse the stored plan and usage before
  credit or pairing checks. At 0% this fallback does not apply. A failed
  stored-plan read is transient. Listen reports `allowance_unavailable`
  and Go cover raises `GoAdmissionUnavailable`.
- A verified first trial charge decline can fund exactly one 48-hour window.
  The webhook transaction creates `users/{uid}.cloud_admission_grace` once.
  The Stripe event timestamp starts the window. Expiry is exclusive.
  A consumed, expired or missing grant cannot fund a request. Redelivery,
  renewal failure, another invoice and calendar changes never extend it.
- A Free account's first pendant pairing funds one seven-day window (R-20261223-01).
  Ring sync writes `users/{uid}.first_device_paired_at` once and may arrive late.
  Expiry is exclusive. An expired stamp or Omi pendant use at least seven days ago
  closes the window even with a newer stamp. Otherwise a live stamp or recent use
  funds it. Use means a non-quarantined conversation
  created with source `omi` or legacy `friend`. Limitless imports cannot establish
  Omi pairing. Shadow sampling stays stamp-only.
  Named and full enforcement check history before grace and support credit.
  Monthly usage, including seconds transcribed in the window, counts against grants.

  **1% phone-first canary exception.** The percentage upload gate reads only the
  user projection for pairing. Either an expired stamp or a verified pendant use
  at least seven days ago permits refusal unless grace or support credit applies.
  Without either proof, keep the monthly answer. The gate never queries history
  or writes a user document.

  Release runs `scripts.admin.backfill_pendant_use` across user documents.
  It resolves the subscription without provisioning, so missing subscriptions
  and expired paid plans qualify when the upload gate treats them as Basic.
  The sweep queries history only for effective Free
  accounts. It stores one Firestore timestamp, `users/{uid}.pendant_use_by_v1`,
  proving use on or before that time. The same bounded history probes below
  prefer expired evidence. A recent witness can establish expiry seven days
  later, potentially later than the actual first use. Repeat with a fresh
  checkpoint for new accounts or previously missing evidence. Failed reads
  leave the page retryable. Undo removes only this field, even after upgrade.

  At monthly exhaustion, `_percentage_pairing_window` checks history for enrolled
  Free accounts. As in named and full enforcement, an expired stamp needs no
  history query. Otherwise check for use through the cutoff, then through now
  only if neither stamp nor older use exists. Each indexed query projects creation
  time and quarantine markers for at most five rows, skipping quarantined and
  malformed rows. A late stamp cannot restart a window closed by earlier use.

  `transcription_allowance.pairing_cloud_window_ends_at` (Unix seconds) tells the
  app the stamp-based end, which may be late. History is admission-only. It is omitted for paid and BYOK accounts, accounts with
  no recorded pairing, and accounts the policy does not cover, so no client
  announces an ending that will not happen.
- BYOK requires enrollment and the request's provider key. It cannot fund an
  Omi-paid dispatch. Support grants fund only their unspent seconds.
- Explicit user click is reserved and has no producer.
- Marketplace reviewers and the release probe are adapter exemptions.
- Basic's displayed limit grants no seconds. Ordinary free admission never
  reads usage. Only finite paid plans and actual support grants need metering.

## Allowed resolver callers

The adapter's wrappers, `routers/{users,sync,stt,budget_choice}.py`,
`utils/{funded_processing,stt_cap_dispatch,locked_content_recovery}.py` and
`utils/conversations/paid_lock_recovery.py` may use the resolver.
The architecture test guards both boundaries.

## Refusal and custody when enabled

An unavailable lookup or invalid meter stops dispatch for now. Signal retry,
never persist a lock, denial or hold, and never acknowledge local custody.
A definitive free refusal keeps the released wire reason
`plan_allowance_exhausted`. Sync refuses before staging. Only a phone-first
client can receive the terminal local answer. Existing held audio
retains its own recovery policy. A refusal returns before the engine pin is read,
so a gated upload never reaches Python or Go Batch admission.
