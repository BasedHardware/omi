# `POST /v1/conversations/from-segments` sends a desktop recording to the realtime sinks

A Mac or Windows recording transcribed on the device never opens a listen stream, so the `realtime_transcript` webhook
and `transcript_processed` apps received nothing for it. After the transcript is stored,
`realtime_webhooks.dispatch_uploaded_transcript` sends its segments once, whole, over the batch dispatcher.

- One Redis claim per conversation (`batch_rt_webhook:upload:<id>:0`): a resent upload sends nothing.
- Skipped: other clients, recordings that ended over two hours ago, and a session whose live row exists under the
  client's own session id (a cloud session whose reconciliation gave up; the socket already sent those words).
- `BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED` turns this off too. Outcomes share the batch counter.
