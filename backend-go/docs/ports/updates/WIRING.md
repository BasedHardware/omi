# updates: what `cmd/apid/mount_updates.go` will do, and why it is not written yet

`cmd/apid` reached `origin/go-port/integration` at `72203ffa5ca` (builder, `b.Env`, generated mount list). The mount file for this unit is **not written**, on purpose.

`updates.Unit` needs five ports. Two can be built from what exists (`Releases`, and the cache half of `Pointers`); three have no adapter: the document-store half of `Pointers` (`updatesstore.PointerSource`), `Previews` and `Policies` (`requests/docstore-global.md`), and `Notices` (`requests/flagstore-notice.md`). A mount file written today would have to hand the unit stand-ins for those, and a stand-in that answers "no pointer" makes every macOS request fall through to the legacy GitHub scan: the channel pointers, which are what a promotion or a rollback moves, would be silently ignored. A unit that does not mount is visible (`apid -print-routes` exits 1 and names the file); a unit that mounts and serves from the wrong source is not. So the file waits for the adapters.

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

`cmd/parityd/unit_updates.go` waits for the same adapters and for the harness kit (`requests/parity-harness-inputs.md`).
