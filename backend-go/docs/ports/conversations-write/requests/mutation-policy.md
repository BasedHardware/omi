# Mutation classification for the five PATCH routes

At e322f78b497 the shared apix.Policy has no effect field or EffectMutation
constant. Please expose the mutation classification in apix and enforce it
at registration before these routes mount in production. All five routes
use Ports.route, with Firebase or admin-key UID authentication, GateEnforced,
and the conversations data domain. Apply the classification there and extend
TestStoredTimingAndRoutePolicy when the shared contract lands.
