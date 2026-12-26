## Marketplace permissions for realtime delivery

The [live provider lane](../live-listen.md#demand-driven-live-provider-lane) and webhook fanout use the same enabled-app lookup. It intersects the published capabilities, integration trigger, actions and notification scopes with the account’s saved permissions. A catalog change alone cannot switch a listener from transcripts to audio.

Existing installs without saved permissions stay installed and need confirmation from the app detail page. Ship the mobile prompt before enforcing grants on the backend. There is no feature flag. The marketplace draft and enabled-app tests cover promotion, renewal and per-account filtering.
