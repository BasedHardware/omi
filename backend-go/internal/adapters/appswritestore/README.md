# App writes

- `TestConcurrentMembership` verifies that competing installs and removals change membership once and balance the Redis install counter.
- `TestVisibility` checks private app access and exclusion of MCP integrations.
- `TestUsernameStopsAfterItsLastCandidate` checks that a generated persona username tries at most 100 names; the API then answers 409.
- The [API tests](../../api/appswrite/README.md) exercise Firestore writes, reviews, key revocation and cache invalidation.
