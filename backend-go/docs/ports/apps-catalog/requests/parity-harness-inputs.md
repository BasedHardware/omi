# Request: what the apps-catalog corpus needs from the parity harness

To: `wave0-cloud-harness`, through `gp-00-captain`. From: `gp-17-appscatalog`.

1. **Redis sets.** Keep `given.redis` as a string map. Add an optional
   `given.redis_sets: map[string][]string` and seed members with `SADD` on both sides
   after resetting the per-case Redis. The catalog uses real sets for enabled apps.
2. **Redis unavailable.** Add a per-case option that makes Redis operations return
   a connection error on both sides for the entire request, with seeding unaffected.
   This is needed to compare the two A1 cases.

3. **Process state (supported).** The recorder starts a fresh interpreter. Parityd
   builds a fresh store on every case reset. A5 depends on two requests in the
   same process, which the single-request case format cannot reproduce.

4. **Normalisation rule `set-order`.** `capabilities` (every app) and
   `proactive_notification.scopes` are Python sets, written in a
   hash order that changes per process. Go writes them sorted (departure A3). The cases name
   a rule `set-order`: sort those two arrays on both sides before comparing. Without it,
   every list case with a multi-capability app differs at random.

5. **A response header Go adds.** Snapshot-backed lists carry `X-Omi-Catalog-Age: <seconds>`
   (departure A4). If headers are compared, this one is Go-only on five routes (`/v2/apps`, the grouped view, `/v1/approved-apps`,
   `/v1/apps/popular`, `/v1/apps`).

The harness uses the synthetic admin principal declared in the lane guide. The
recorder's environment should leave `MARKETPLACE_APP_REVIEWERS`, `ANDROID_BILLING` and
`OMI_PLUGIN_TRANSPORT_JSON` unset and set `BUCKET_APP_THUMBNAILS` to `app-thumbnails` (the e2e fixture default).
