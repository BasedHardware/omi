# Local delivery deaths name the client build (SCA-7923)

This change adds diagnostics only. Outcomes, metrics, alert rules, recovery and routing are unchanged.

## Why

Starting 2026-12-04, Soniox live teardown failures grew from ~2% to ~10% (`ro-prod`). The growth is mostly
`send_queue_full`, one of the local delivery deaths: the outgoing audio queue to the provider overflowed in
this process. The rise lines up in time with mobile build rollouts, but neither `omi_live_stt_*` nor the
death path records the client build. So it cannot be tied to a release.

## What

`note_session_local_exclusion` now emits one WARNING line when a provider dies of a local delivery death
(`send_queue_full`, `replay_send_stalled`, `delivery_expired`):

```
live_stt_local_delivery_death provider= reason= platform= app_build= codec=
```

- **Fields are bounded.** Each field passes through an existing helper: `bounded_provider`,
  `bounded_client_platform`, `sanitize_app_build` with `bounded_app_build`, or a closed codec set.
  Anything else is logged as `other` or `unknown`. No uid, session or conversation identifiers are logged.
- **It is a log line, not a Prometheus label.** `app_build` is unbounded across releases, so adding it as a
  label on `omi_live_stt_terminal_total` would multiply that series' cardinality by the number of live builds.
- **It never raises,** so telemetry cannot fail the death path.

Go needs no change: this is Python-only listen telemetry.

## Rollout and readback

The line is always on: log-only, no flag; roll back by reverting. Expected volume is the local-death rate
(tens per hour). After the listen deploy, count `textPayload:"live_stt_local_delivery_death"` on `ro-prod`,
grouped by `reason, platform, app_build`. A concentration in one build makes the case on SCA-7923 that the
rollout caused the rise.
