# devtail

Dark developer HTTP unit. Supply a Store to Unit. There is no binary registration.

- `TestRouteInventory` pins the 19 method and path pairs and their gate.
- `TestScopeDefaults` distinguishes legacy nil scopes from explicit empty scopes.
- `TestInvalidBodies` and `TestSearchValidation` cover validation before mutation.

See [the audit](../../../docs/ports/devtail/DESIGN.md) for ownership and remaining integration work.

### Developer status after key writes

Python's `utils.app_integrations._is_developer` reads `utils.dev_cache._DEV_STATUS_CACHE`,
a lock-protected, process-local `TTLCache(maxsize=4096, ttl=300)` keyed by uid.
The Python create and delete handlers evict only their own process's entry.
There is no Redis status key or remote eviction endpoint. Go commits directly to
Firestore. Python processes can retain the prior proactive-notification exemption
or cap for up to 300 seconds after a first create or last delete. Immediate
cross-process invalidation requires a change to the Python reader.
