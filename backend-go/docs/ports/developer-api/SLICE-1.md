# Developer API Slice 1 handoff

This branch stages the 17 GET routes in `developer.Unit`. Slice 2 and the routes staying on Python have no Go registrations. The draft has no apid or parityd registration.

## Shared wiring

- Register `devapistore.NewAuthenticator` as `apix.AuthDevAPIKey`. The credential store requires a single existing-document update before the deletion gate. Add a docstore capability limited to `dev_api_keys/{id}` that updates `id`, `last_used_at`, `app_id = developer_api` and the normalized `scopes` in one write. Preserve null versus an empty array and return `docstore.ErrMissing` when the document disappeared. The emulator tests bind the port to an existence-preconditioned Firestore update.
- Move the staged admission sequence to the shared apix hooks when they land. The shell already performs key lookup and the deletion gate. The unit runs cutover, directory, daily cap, scope and ordered custom buckets after the gate. Bind both Firebase key lists and the MCP scope contract to the Firebase bearer refusal shape in `devapistore.FirebaseBearer`. Reserve the existing Firebase auth contract for its current callers.
- Adapt gp-16, gp-19, gp-21, gp-23 and gp-25 to the interfaces in `internal/api/developer/ports.go`. The conversation and memory ports require their canonical read authorities. Preserve the three encrypted list caches, the task writer-ticket version, the list budgets, the point-read missing caches, and the legacy filter and paging behavior described by [consumer ports](requests/consumer-ports.md). Match the access profiles and nested fields against the Python recorder before registration. Credential metadata also needs snapshot create time when the persisted date cannot be parsed.
- Screen cursors use the released Python envelope and resume across both runtimes. The parser still needs a shared apix query-name view for the released unknown-parameter rules.
- Add a `developer-api` entry in `parity/units.json` with `internal/api/developer/**` in `go_paths`, the 17 routes and the fixture rule IDs. This associates the existing design document with the package in archcheck and enables parity lanecheck. Then add the apid mount function and regenerate mountgen. Add the parityd factory in its shared register table. Keep the exact Python search routes ahead of the parameterized Go detail route in the migration router. Exercise every Python-owned path and method through the effective router.
- The seed fixtures have `then: null`. After registration, record and replay them with emulator services and expand coverage for populated pages, locked and malformed records, cursor transitions and refusal order. Use [integration requests](requests/integration.md) for ramp evidence.

## Cost contract

A cache hit makes four Redis GETs. A valid miss makes five Redis GETs, one atomic Lua cache fill, one Firestore query and one existing-document update. The marker is permanent and the positive entry expires after 3600 seconds. A request requires a confirmed active marker at the final checkpoint. The limiter spends one atomic counter operation per bucket after scope admission.
