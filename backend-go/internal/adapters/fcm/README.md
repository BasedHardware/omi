# FCM HTTP v1

One OAuth-authenticated request sends one device message. Permanent registration failures return a stale result. The caller owns cleanup and retry decisions.

`TestSend` covers the contract, cancellation and size limits. No binary registers this adapter.
