# First-run sessions on old app builds stay live (2026-12-09)

**What.** `config.server_batch.request_reason` returns `first_run_voice` when the listen session comes from
iOS 1.0.603–1.0.605 or Android 1.0.603–1.0.606 (`X-App-Version`) and the account has not finished onboarding
(`users/{uid}.onboarding.completed` and `device_onboarding_completed` both not true). The session then gets live
STT and no batch custody, the same path as `onboarding=enabled` sockets. Every other mobile session is unchanged.

**Why.** Those builds show the first-run voice step ("Omi is already listening") and enable Continue only after at
least one live server word (app #26852). With `SERVER_BATCH_ONLY_MOBILE_PERCENT=100` a mobile session gets no live
words, so the step never finishes. PostHog, 48 h to 2026-12-09 21Z: iOS 1.0.605 131 people started the step,
120 skipped while listening, 5 finished (all 5 with live words). The app fix (#27555, full voice bar is enough)
ships in iOS 1.0.606 and Android 1.0.607; this covers people who pair on an older build before they update.

**Local preview (2026-12-10).** The first real session after rollout (iOS 1.0.605, 02:17Z) still got no live
words: the build declares `local_preview=enabled`, the session was admitted to the local-preview lane, and its
socket audio was claimed into batch custody (`listen_preview_batch_custody`). A first-run session on these builds
is now refused there (`omi_listen_local_preview_sessions_total{outcome="first_run_voice"}`) and is not granted the
phone-file lane (`mobile_standard_batch`), so its pendant audio stays on the socket with a live stream.

**Cost and reach.** One extra `users/{uid}` read per connect, only for the listed builds. Sample of 400 daily
actives on those builds: 380 completed onboarding, 2 have no `onboarding` field (they also go live).

**Failure.** A failed onboarding read keeps the session on batch-only (today's behavior) and records
`record_fallback(component='stt_live_session', outcome='degraded')`. Metric:
`omi_listen_server_batch_suppression_total{decision="live",reason="first_run_voice"}`.

**Removal.** Delete `FIRST_RUN_LIVE_WORDS_BUILDS` and the reason once those builds stop connecting.
