# Request: what the apps-catalog corpus needs from the parity harness

To: `wave0-cloud-harness`, through `gp-00-captain`. From: `gp-17-appscatalog`.

The 79 cases in `parity/corpus/apps-catalog/` are unrecorded. They assume five things the
harness spec does not settle. Tell me the real form of each and I regenerate the files (the
generator is one script; no case is hand-edited).

1. **`given.redis` seed shape.** The spec shows only `{}`. The cases write
   `{"<key>": {"string": "<value>"}}` and `{"<key>": {"set": ["<member>", …]}}`. Every route
   but the static lists reads Redis: `plugins:{id}:installs`, `plugins:{id}:reviews` (a JSON
   object), `users:{uid}:enabled_plugins` (a set), `users:{uid}:paid_apps:{id}`,
   `apps:{id}:money_made`, `apps:{id}:usage_count`, and in one case the shared catalog key
   `cache:Z2V0X3B1YmxpY19hcHByb3ZlZF9hcHBzX2RhdGE6djI=`.

2. **A Redis fault.** The two A1 cases write
   `"faults": [{"target": "redis", "kind": "unavailable"}]`. The Python side of these cases
   needs Redis refusing connections for the whole request.

3. **Process state between cases.** Python keeps three per-process memories these routes
   read: the 30 s catalog cache (`backend/database/cache_manager.py`), the 30 s deletion
   marker memory (`backend/database/account_deletion_marker.py:37-71`) and the 30 s per-user
   slice. A recording is only repeatable if each case starts with them empty: a new process,
   or a clock step of more than 30 s plus deletion of the two `cache:` keys. The Go side
   needs the same (a new `appsstore.Store`, or the clock step). One Python value also depends
   on earlier requests in the same process: `score` on `/v1/approved-apps`, `/v1/apps` and
   `/v1/apps/popular` is the stored field unless a `/v2/apps` list ranked the same cached
   objects first (DESIGN.md departure A5).

4. **Normalisation rule `set-order`.** `capabilities` (every app) and
   `proactive_notification.scopes` are Python sets, written in a
   hash order that changes per process. Go writes them sorted (departure A3). The cases name
   a rule `set-order`: sort those two arrays on both sides before comparing. Without it,
   every list case with a multi-capability app differs at random.

5. **A response header Go adds.** Snapshot-backed lists carry `X-Omi-Catalog-Age: <seconds>`
   (departure A4). If headers are compared, this one is Go-only on five routes (`/v2/apps`, the grouped view, `/v1/approved-apps`,
   `/v1/apps/popular`, `/v1/apps`).

Also: the test principal is written `Bearer <test admin key><uid>`, as in the spec; the
recorder's environment should leave `MARKETPLACE_APP_REVIEWERS`, `ANDROID_BILLING` and
`OMI_PLUGIN_TRANSPORT_JSON` unset and set `BUCKET_APP_THUMBNAILS` to any fixed name.
