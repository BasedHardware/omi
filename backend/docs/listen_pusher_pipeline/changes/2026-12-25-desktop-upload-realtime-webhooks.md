# `POST /v1/conversations/from-segments` sends an on-device Mac recording to the realtime sinks

A Mac recording transcribed on the device never opens a listen stream, so the `realtime_transcript` webhook
and `transcript_processed` apps received nothing for it. After the transcript is stored,
`realtime_webhooks.dispatch_uploaded_transcript` sends its segments once, whole, over the batch dispatcher.

- One Redis claim per conversation (`batch_rt_webhook:upload:<id>:0`): a resent upload sends nothing.
- Sent only when `client_session_id` starts with `macos-local-`, the name the Mac app gives a session that never had
  a live id. Any other upload may hold words a live socket already delivered: a Mac cloud session uploads under its
  live id, and Windows names screen recordings and rescued live sessions alike (`local-<uuid>`).
- Recordings that ended over two hours ago are skipped. An upload whose process dies before the send is never sent.
- `BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED` turns this off too. Outcomes share the batch counter.
