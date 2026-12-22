# SCA-3656 Listen exposure and sustained idle

[Background vendor STT](../live-listen.md#background-vendor-socket-pause) retains its
existing admission and coverage requirements. The fleet custody timestamp
includes every receiver, even when no vendor socket has been retired.

For a rollout, use `omi_listen_background_stt_last_risk_timestamp_seconds`
on the fast Listen scrape. It starts at zero. The first vendor retirement
marks the receiver before the drain. Archive failures, capacity refusals,
timeouts and relay backpressure after that point update the timestamp,
including delayed commits after resume. A reconnect starts unexposed.
This conservative receiver boundary can include a later recording. Keep
the fleet alert independent.

Hold on absent or mixed metric coverage. Check every Listen pod exporting
the fleet gauge exports the new gauge before using the last 15 minutes of
its values. A recent nonzero risk stops the ramp. Zero closes or insufficient
resumes cannot qualify a ramp. The bulk scrape exposes
`omi_listen_background_stt_sessions_total{stage}` once per selected session
per observed stage. Compare selected, background, batch_owner, covered and
eligible with socket closes and resumes. Background and batch ownership can
arrive in either order. Only eligible requires simultaneous readiness.

[Soniox idle transport](../live-listen.md#soniox-idle-transport) now retries
a refused close after sustained quiet by default. A refusal counts once per
episode even if the transport subsequently closes. Measure connected seconds
per live hour, reopen latency and failures, speaker continuity, final delivery
and settled vendor spend. Roll back with `SONIOX_IDLE_CLOSE_REFUSED_ENABLED=false`
for new sessions. Background pause remains independently reversible with
`LISTEN_CLOSE_VENDOR_STT_ON_BACKGROUND_PERCENT=0` and a session drain.
