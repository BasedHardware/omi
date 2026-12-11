# updates: what `cmd/apid/mount_updates.go` will do, and why it is not written yet

`cmd/apid` reached `origin/go-port/integration` at `72203ffa5ca` (builder, `b.Env`, generated mount list). The mount file for this unit is **not written**, on purpose.

The parity factory uses the real Redis caches, the GitHub stub and the read-only Firestore registry adapter. The production mount still needs the maintenance-notice reader and complete administrative routes. See `requests/flagstore-notice.md`.

## When the adapters exist

```go
func mountUpdates(b *builder) (apix.Unit, error)
```

Reads, all through `b.Env`, every key before validating any:

| Key | Use | Absent |
| --- | --- | --- |
| `DESKTOP_UPDATE_POINTERS_MODE` | `legacy` (any case) selects `updates.PointersLegacy`; anything else `PointersPrimary` (`backend/routers/updates.py:615`) | `PointersPrimary` |
| `GITHUB_TOKEN` | bearer for the release list (`githubreleases.Config.Token`) | unauthenticated calls |
| `DESKTOP_PREVIEW_PUBLISH_KEY` | the preview publish and delist routes' `Route.Verify` | those routes refuse every request, as Python does (`updates.py:1122-1125`) |
| `BETA_PROMOTION_TOKEN` | the promote-candidate and reserve routes' `Route.Verify` | those routes refuse every request (`updates.py:1128-1133`) |

Constructs, with no I/O: one `safehttp.Breakers` and `githubreleases.New` (base `https://api.github.com`, repository `BasedHardware/omi`); `updatesstore.NewReleaseLists(b.Redis, github, b.Clock, "", observe)` with an empty namespace so the keys are Python's; `updatesstore.NewPointerCache` and `updatesstore.NewPointers(cache, source)`; the document-store adapters over `b.Docs`; then `updates.Unit(updates.Ports{…})`.

Also needed from `cmd/apid` before the unit mounts: an authenticator for `apix.AuthAdminKey` (`cmd/apid/README.md` says the admin-key classes are not wired yet); `POST /v2/desktop/clear-cache` declares it.

`cmd/parityd/unit_updates.go` provides the named factory. See `requests/parityd-registration.md` for the shared registration.
