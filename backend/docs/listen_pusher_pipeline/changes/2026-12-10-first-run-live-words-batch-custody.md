# First-run live words and batch custody on reconnect

New first-run captures on iOS 1.0.603–1.0.605 and Android 1.0.603–1.0.606 still get live words. A capture already owned by batch keeps that custody when the first-run decision changes between connections.

If a batch-only socket encounters an unowned row on resume, it closes with 1013 and asks the client to reconnect. This keeps an existing batch obligation attached to its capture and prevents a socket without live STT from accepting audio the batch writers cannot take.

The fix uses the existing rollout configuration and adds no flag. The environment, wire, and payload contracts are unchanged.

[SCA-7980](https://multica.ai/scaling-forever/issues/01a25d98-de1a-7f1a-bbde-9c3d9ede6aea) · [PR #27966](https://github.com/BasedHardware/omi/pull/27966) · [Review review-20261209t212656-8e67 on SCA-7856](https://multica.ai/scaling-forever/issues/01a25cb2-22d7-72da-880c-353b5d4e45e5)
