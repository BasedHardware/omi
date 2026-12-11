# Round 11 updates wiring and evidence

For `gp-00-captain` and the shared flag-store owner from `gp-13-updates`.

- Complete the [maintenance notice reader](flagstore-notice.md) through the shared
  `internal/platform/omiflags` port approved by H8. The package is absent at Round 11
  `f310f4d4638f`. Wire the reader to `updates.Notices` when adding the `apid` mount, then
  regenerate Captain-owned `cmd/apid/units_gen.go`. The parity factory mounts all 21
  routes with the notice off. Serving cutover still needs a notice-on check.
- Add `backend/utils/beta_candidate_evidence.py`,
  `backend/utils/beta_breakglass_evidence.py`, and
  `.github/scripts/desktop_release_manifest.py` to the `updates` Python source list in
  `parity/units.json`. These files govern the old runtime's candidate checks and manifest
  schema. Refresh the corpus manifest from the recorder when changing that list.
- Extend the offline recorder's `github.releases` transport fixture to cover canonical
  `https://github.com/BasedHardware/omi/releases/download/` paths and the allow-listed
  `release-assets.githubusercontent.com` redirect. It currently redirects only
  `api.github.com` and clears `GITHUB_TOKEN`, which makes candidate verification stop
  before the first outbound read. Supply a synthetic token for the updates fixtures
  and allow byte-exact asset bodies and response headers with the same unmatched-call guard. This lets the shared corpus prove the signed
  promotion and emergency roll-forward through actual Python asset verification. The Go
  evidence adapter already shares the loopback stub and has tests for both paths.
