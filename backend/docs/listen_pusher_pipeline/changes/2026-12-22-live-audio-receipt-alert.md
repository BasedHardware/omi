# Live audio receipt alert

Listen, Pusher and pushd count a socket once when durable custody ends with
audio still missing a receipt. A successful retry clears the risk for that
window. Projection, producer bookkeeping and ACK failures after storage do
not count. The metric attributes a failure to the reserved bucket mode when
known and uses `unknown` before routing.

Listen checks held audio when retries expire, which can be after disconnect.
Packs discarded for a confirmed user deletion do not page. With holds off,
Listen checks at the final disconnect flush.

Deploy the emitters and confirm baseline scrapes before importing the
Telegram rule. A positive five-minute increase or missing data triggers
the page. No new flag, wire change or storage change is required.

See the [custody runbook](../../runbooks/audio-durable-outbox.md) and
[session tests](../../../tests/unit/test_live_audio_unreceipted.py).
