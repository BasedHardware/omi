# Desktop proxy Slice 1a staging handoff

Slice 1a stages the seven public routes from DESIGN rev 3. The D-5 provenance
field is `"runtime_implementation":"go"`. Readiness and VM tombstones keep
their Python response bodies. The readiness adapter maps Redis failures to the
closed wire classes without returning Redis diagnostics. D-7 applies to the
Slice 2 proxy's provider transport errors.

## Composition

- `desktop.New(desktop.Config, desktop.RedisReadiness, hasEnv) (apix.Unit, error)`
  builds the unit. Pass a boot-time presence function backed by
  `os.LookupEnv` and return the error before starting the listener. The check
  refuses provider credentials even when present with an empty value. Ambient
  workload identity must lack provider permissions in the deployment.
- Populate the optional release fields from `OMI_DESKTOP_RELEASE_TAG`,
  `OMI_DESKTOP_RELEASE_SHA`, `OMI_DESKTOP_RELEASE_CHANNEL`,
  `OMI_DESKTOP_BACKEND_RELEASE_SHA`, and `OMI_DESKTOP_BACKEND_RELEASE_CHANNEL`.
  Use `OMI_BACKEND_RELEASE_SHA` as `FallbackBackendSHA`. Preserve the presence
  of empty desktop release fields.
- The sole port is `RedisReadiness.Ping(context.Context, apix.Call) rules.ProbeResult`.
  Use `desktopstore.NewRedisReadiness(*redisx.Client)` with the process-owned
  Redis client when `REDIS_DB_HOST` is nonempty. Pass a nil interface when
  Redis is unconfigured. There is no tenant store in Slice 1a.
- Routes use `AuthNone` and `GateNone`. Keep the built-in gp-33 auth fences
  scoped to tenant auth. The root policy uses the ServeMux exact pattern
  `/{$}` and corresponds to `GET /` in the Python manifest and corpus.

## Round 13

- Append `backend-go/internal/api/desktop` and
  `backend-go/internal/adapters/desktopstore` to the gp-43 row of
  `docs/ports/integration/lanes.tsv`. Register the matching `go_paths` in the
  parity unit when preparing its recorded corpus. This mapping also tells
  `make arch` to use the existing `desktop-proxy/DESIGN.md` for
  `internal/api/desktop`. Stage verification uses a temporary registry until
  the Captain adds the mapping.
- Review the seven manifest policies and resolve root, health and readiness
  dispatch before registering the mount. Confirm the target ops and API
  listeners and the shared Python `main:app` route precedence.
- Convert the 14 draft vectors in
  `internal/api/desktop/testdata/slice-1a/cases.json` to recorded parity cases
  against the desktop Python surface. `TestDraftParityFixtures` checks the
  draft responses against apix. The recorder supplies the Python oracle.

## Remaining gates

- **1a traffic** requires the apix mount and recorded cases.
- **1b** (#4, #6, #7) requires 1a plus G1 cutover, G2 plane resolution and G3 BYOK.
- **2a** requires 1b, the gp-11 gateway desktop surfaces including streaming,
  gp-27 quota and entitlement ports, and the approved design review dispositions.
  **2b** also needs gp-11 BYOK forwarding and `/v1/messages`.
  **2c** also needs the P-1 realtime mint decision.
