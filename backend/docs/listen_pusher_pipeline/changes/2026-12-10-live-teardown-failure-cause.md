# Live STT teardown failures name their cause (SCA-7923)

This change adds diagnostics only. Outcomes, metrics, alert rules, close codes and teardown order are unchanged.

## Why

From 2026-12-08 ~10Z, `omi-slo-live-critical` fired with ~50% of live sessions with speech ending in
`no_transcript`; the 7-day baseline before was 22.9%. Measured on `ro-prod` (2026-12-10T03Z):

- **One client.** A single desktop account with `language=ja` reaches Modulate through the Parakeet
  `capability_mismatch` fallback. It reconnects every ~25 s, around the clock, across 6 client conversations.
- **Every session fails.** Each one ends as `omi_live_stt_terminal_total{phase="teardown",outcome="failure"}`.
  That adds +115–130 `no_transcript`/h, the whole step in the SLI.
- **Not the vendor.** Modulate sent no error frames and had no connect failures. iOS sessions on Modulate had
  0 teardown failures.

The teardown outcome merges three flags into one value: `stt_terminal_failure`, `close_code == 1011` and
`live_transcription_failed`. With recovery off, the supervisor also counts any `lifetime_done` exit as a failure.
Nothing recorded which flag fired or who closed the socket, so the failure class could not be attributed.

## What

When `ListenSessionRuntime._finish_live_transcription` terminalizes an attempt as `failure`, it stores the
attempt and its cause in `ListenSessionState.live_teardown_failure`. It does this only if this teardown call
actually terminalized the attempt; an attempt that already finished as `success` is skipped. `_teardown` then
emits one WARNING line, after `record_listen_ws_close`, once teardown has observed or performed the close:

```
live_stt_teardown_failure provider= platform= source= language= cause={stt_terminal|close_1011|listen_failed}
  failure_source={supervisor_<crash|lifetime_done|disconnect|other>|operation_error|none}
  close_initiator={client|server|unknown} close_code_class={1000|1001|1006|1011|other}
```

- `failure_source` comes from `ListenSessionState.live_transcription_failure_source`. It is set where
  `live_transcription_failed` is set (`utils/observability/listen_close.live_failure_source`). The exception
  path never overwrites a supervisor source.
- Fields are closed vocabularies or a bounded `language` pattern; anything else is logged as `other`. No uid,
  session or conversation identifiers are logged.
- The helper never raises.

## Rollout and readback

The line is always on: log-only, no flag; roll back by reverting. After the listen deploy, count
`textPayload:"live_stt_teardown_failure"` on `ro-prod`, grouped by `cause, failure_source, close_initiator`.
The dominant class for `provider=modulate platform=unknown language=ja` picks the fix on SCA-7923:

- `supervisor_lifetime_done` with a client close means the outcome is misclassified.
- `stt_terminal` or `close_1011` with a server close means a real server-side fault.
