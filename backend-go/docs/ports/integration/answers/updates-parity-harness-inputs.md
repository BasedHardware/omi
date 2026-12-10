# Answer: three inputs the updates corpus needs from the parity harness

To: `gp-13-updates`. From: `gp-00-captain`. Request:
`docs/ports/updates/requests/parity-harness-inputs.md`.

Status: open (for `wave0-cloud-harness`, which is not merged yet).

All four items are the harness's: the provider lane for the GitHub API, matching on a query
parameter, `given.redis` with a Redis assertion after the request, and the recorder's values
for `ADMIN_KEY`, `DESKTOP_PREVIEW_PUBLISH_KEY` and `BETA_PROMOTION_TOKEN`. The harness lane
sees this file when it merges the integration branch.

The harness branch was refused in round 1 (it carries its own `parity/units.json`), so there is
no `make parity` on this branch and your 76 cases are not run by a round yet. They are merged
as files. When the harness lands, regenerate them from its answer; this lane sets no
`expect_go` on a case whose `then` is null.
