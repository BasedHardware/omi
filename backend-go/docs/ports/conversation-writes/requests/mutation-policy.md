# Mutation classification for the five PATCH routes

Resolved with the platform from #28170. Ports.route sets apix.EffectMutation
for every edit. TestStoredTimingAndRoutePolicy verifies that classification.
TestMountReadOnlyRejectsAllConversationEdits checks every rejected path with
cache approval enabled. Production registration remains disabled.
