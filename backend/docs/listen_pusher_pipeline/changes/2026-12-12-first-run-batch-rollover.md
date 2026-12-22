# Batch custody across first-run recording rollover

A batch-only listen socket requests continued batch custody when it creates a successor to a capture it already owns. This lets the successor retain the batch record-lane owner and the server-batch marker even when the first-run live-words policy applies. New first-run captures still select live STT.

At connection time, conversation preparation adopts the capture before the receiver selects STT. An unowned capture can therefore resume with a live provider. After batch-only admission, the 1013 reconnect guard protects rollovers that encounter an unowned capture because the socket has no live provider.

This follows the existing [batch custody policy](../record-admission.md#server-batch-only-capture-by-platform) and uses the existing rollout configuration. Regression coverage exercises both prepare paths, the mid-session refusal, and durable successor reservation.

[SCA-8734 follow-up](https://multica.ai/scaling-forever/issues/01a26b25-9c2c-7274-8b66-26e0e1300c3c) · [PR #27966](https://github.com/BasedHardware/omi/pull/27966)
