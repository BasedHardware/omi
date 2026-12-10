# githubreleases: the release list of the Omi repository

Implements the updates unit's release-list read against the GitHub API
(`GET /repos/BasedHardware/omi/releases?per_page=100&page=N`), replacing
`backend/utils/github_releases.py`'s fetch loop. It reads through `platform/httpx` and one
`platform/safehttp` breaker per GitHub origin. It caches nothing and decides nothing about what a
caller is served: it returns a `rules.Fetch` outcome and the updates unit's release-list plan
decides (`internal/api/updates/rules/releaselist.go`).

`testdata/releases_page.json` is one page recorded from the public API on 2026-12-10, with the
`author` and `uploader` objects set to null and the account hashes of `allow_uid_sha256`
replaced by hashes of synthetic ids. No test uses a token or the network.

Not here yet: the beta-evidence reads (`releases/tags/{tag}`, `git/ref/tags/{tag}`, `compare`)
and release-asset downloads. The downloads need a byte-exact body and an allow-listed redirect,
which `platform/httpx` does not offer (`docs/ports/updates/requests/httpx-raw-get.md`).

| Rule | Test |
| --- | --- |
| A refresh keeps the releases whose tag the feed accepts, exactly as GitHub sent them, and sends a bearer token only when one is configured. | `TestListKeepsTheReleasesOfOneFeedFromARecordedPageAndSendsNoTokenWithoutOne`, `TestListSendsTheTokenAsABearerWhenConfigured` |
| Pages are read until one is shorter than 100; an empty page ends the list; nothing matching is `FetchEmpty`. | `TestListReadsPagesUntilAShortOne`, `TestAnEmptyPageEndsTheListAndNothingMatchingIsEmpty` |
| Any page that fails, is rate limited, or is a 200 that is not a list makes the whole refresh `FetchFailed` and returns no releases, with a closed cause. | `TestAPageThatFailsAfterEarlierPagesFailsTheWholeRefreshAndReturnsNothing` |
| At most 20 pages are read; a full twentieth page is `FetchCapped`. | `TestThePageCapIsReportedAsCappedAndStopsAsking` |
| Five failed refreshes open the breaker: GitHub is not asked again for 30 s, then one probe is let through. | `TestFiveFailedRefreshesOpenTheBreakerAndGitHubIsNotAskedUntilItRecovers` |
| A refresh for a request that has ended asks nothing and does not count as a GitHub failure. | `TestARefreshForARequestThatEndedAsksNothingAndDoesNotCountAgainstGitHub` |
