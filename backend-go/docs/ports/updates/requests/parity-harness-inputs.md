# Request: three inputs the updates corpus needs from the parity harness

From lane `gp-13-updates`, 2026-12-10. For: `wave0-cloud-harness`.

The harness guide (`backend-go/docs/port-lane.md`) and the kit (`cmd/parityd`, `make parity*`) are not on `origin/go-port/integration` (`911abdbeb42`). The 76 cases under `backend-go/parity/corpus/updates/` were written from `cloud-harness-spec.md` alone, with `"then": null`. Three things in them are this lane's guess and need the harness's answer; the generator (`docs/ports/updates/corpus/gen_cases.py`) changes all cases at once.

1. **A provider lane for the GitHub API.** The cases use `"lane": "github.releases"` with `"match": {"path": "/repos/BasedHardware/omi/releases"}`. Both runtimes must be pointed at the stub: Python builds the address inline (`https://api.github.com/…`, `backend/utils/github_releases.py:51`), so the recorder has to redirect that host, Go from `githubreleases.Config.Base`.
2. **Matching on a query parameter.** The two cases for a refresh that fails on its second page (`updates-u2-firmware-page2-fails-serves-lkg`, `updates-u2-firmware-non-list-page-not-cached`) need different responses for `page=1` and `page=2`. They use `"match": {"path": …, "query": {"page": "2"}}`; the spec shows only `path` and `body_contains`.
3. **`given.redis`.** The cache cases seed Redis keys (`cache:` + base64 of the path) with a JSON string value. The cases use `{"<key>": "<value>"}`. A TTL is not needed for seeding, but the U5 cases assert a Redis value after the request (the last-known-good pointer copy is rewritten), and the spec's `then` has no `redis_after`. Without it U5 is asserted only by the Go adapter test `TestACommittedMoveReplacesBothCachedCopiesAndRaisesTheFloor`.

Also needed to record the admin cases: the values the recorder gives `ADMIN_KEY` (the cases assume `apitest.TestAdminKey`), `DESKTOP_PREVIEW_PUBLISH_KEY` and `BETA_PROMOTION_TOKEN`. The corpus has only refused-key cases for the last two until those are known.
