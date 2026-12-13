# SCA-3656 Stage 1 background vendor STT

Listen retires the current paid provider socket after a valid background report
once the ordinary lifecycle read confirms native batch ownership and materialized
audio and content for the current recording. Durable original storage, archive
read admission, consent and the PCM relay must be available. An owner reservation
or an open archive alone can still leave a fresh row eligible for empty-recording
cleanup. Sessions without the coverage proof keep their existing stream.

Foreground and visible reports reopen the normal provider selection with a
fresh epoch. Capture continues during the handshake. Up to two seconds of
foreground PCM are retained in the live scratch buffer while the provider opens.
Recording rotation or loss of the coverage proof restores live routing. The
independent archive, pusher and batch capture paths use their existing contracts.

## Proposed rollout

- Release enables this first on a dev probe and exercises background speech,
  foreground speech, manual End, offline reconnect and saved transcript
  completeness. Then ramp Backend Listen at 1%, 5%, 25% and 100% of the stable
  owner cohort, subject to the recording-level coverage gate. Target Jan 15,
  2027 for a final decision by Goal Margin and Release.
- Compare each cohort against a contemporaneous control for at least 24 hours
  and through a settled daily Soniox vendor-usage readback. Require lower
  Soniox dollars per day after normalizing for eligible capture time, stable
  client-observed first-word p95 on resume, zero confirmed lost speech or
  custody gaps, and stable offline reconnect and Listen 5xx rates.
- Set `LISTEN_CLOSE_VENDOR_STT_ON_BACKGROUND_PERCENT=0` and drain existing
  Listen connections to roll back. Cohort assignment is pinned for each socket.

Watch `omi_listen_background_stt_socket_closes_total`,
`omi_listen_background_stt_redials_suppressed_total`,
`omi_listen_background_stt_resumes_total{reason,outcome}` and
`omi_listen_background_stt_resume_open_seconds`. Resume-open measures socket
readiness. Drive first-word measurements with speech immediately after the
foreground report and observe the first transcript delivered to the client.
