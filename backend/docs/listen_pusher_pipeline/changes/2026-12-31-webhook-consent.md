## Webhook destinations and account consent

The [live provider lane](../live-listen.md#demand-driven-live-provider-lane) uses the account’s enabled apps. A saved grant must cover the exact webhook URL before delivery can use it. Grants saved before destination tracking pause webhook delivery until the account renews from app details. Installs without a saved grant retain the published legacy baseline through promotion.

The review prompt shows the receiving host and binds approval to a digest of the entire URL. Changing a path or query also requires renewal. The marketplace draft regression test exercises catalog review, stale prompts and per-account delivery.
