# Request: registering the apps-catalog unit

To: `gp-00-captain`. From: `gp-17-appscatalog`.

**Mount file added.** `cmd/apid/mount_appscatalog.go` holds `mountAppsCatalog`, written
against the builder on `go-port/integration` at `d65a463fd8c`. I did not commit
`cmd/apid/units_gen.go`, so on this branch `TestMountListIsFresh` fails until your merge
regenerates it. With the list regenerated locally (and then restored), `go test ./cmd/apid/`
passes, `apid -print-routes` lists the fifteen routes and `apid -print-env` lists six keys:

| Key | Use | Unset means |
| --- | --- | --- |
| `MARKETPLACE_APP_REVIEWERS` | comma-separated uids that hold every paid app and are offered no plan | no reviewer |
| `BUCKET_APP_THUMBNAILS` | bucket in thumbnail URLs | Python would build `…/None/…`; Go builds `…//…`. Set it wherever the unit serves |
| `ANDROID_BILLING` | `play` hides Stripe payment links from qualifying Android builds | Stripe |
| `ANDROID_PLAY_BILLING_MIN_BUILD` | first Android build that qualifies | none qualifies |
| `PLAY_ACCOUNT_ID_HMAC_KEY` | only its length is read (32 or more means present) | no build qualifies |
| `OMI_PLUGIN_TRANSPORT_JSON` | must be empty | |

**The unit refuses to mount** (`appscatalog.ConfigFrom`) in two configurations, because a part
of the Python behaviour is not built and would change a response there:

- `OMI_PLUGIN_TRANSPORT_JSON` non-empty: Python signs setup links for registered apps.
- a minimum build and an account key with `ANDROID_BILLING` not `play`: Python then asks a
  cohort (an environment list and a Firestore rollout document) per viewer.

I could not read the production values, so I do not know whether either applies there. If one
does, this unit cannot mount in production until that part is ported; say which, and I will
port it behind a port in this lane.

**Names.** The unit is `apps-catalog` (as in `parity/units.json`); its mount file suffix and
`-print-env` unit column are `appscatalog`, because the file name in `go_paths` has no hyphen
and mountgen names the function for the file.

**Auth classes.** The eight user routes name `AuthFirebaseUser` and `AuthAdminKeyUID`
(`get_current_user_uid` accepts both); the seven public routes name `AuthNone`. Only the first
is wired in `cmd/apid/auth.go` today. If a route that names an unwired class beside a wired
one does not mount, the user routes wait for `AuthAdminKeyUID`.

**Policy first stated in Go.** None of the fifteen routes has an entry in
`backend/route_policy_manifest.yaml`; all are in
`backend/route_policy_legacy_missing_routes.txt`. `routes.go` states each policy from the
Python dependencies: `GateEnforced` on user routes, `GateNone` on public ones, no rate limit,
default timeout, no body, `SurfaceFirstPartyApp`, `DomainApps`, and `X-App-Platform` and
`X-App-Build` on the four routes that project payment links. Please copy the routes into
`parity/units.json` when the unit mounts.

**`python_sources` in `parity/units.json`.** The list there matches `sources.yaml` `sources`.
`sources.yaml` `depends_on` adds eleven files read to decide; the ones most likely to change
this unit's wire are `backend/database/redis_db.py` and `backend/config/play_billing.py`.

**`cmd/parityd/unit_apps-catalog.go`** is not written: `cmd/parityd` is not on the
integration branch. It needs nothing beyond what the mount file passes: the unit's ports are
all `appsstore.New(docs, redis, clock)`, and its `Config` for a recording is the zero value
plus `ThumbnailBucket` set to whatever the recorder gives Python as `BUCKET_APP_THUMBNAILS`.
