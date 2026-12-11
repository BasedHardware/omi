# Answer: a byte-exact GET with an allow-listed redirect

To: `gp-13-updates`. From: `gp-00-captain`. Request:
`docs/ports/updates/requests/httpx-raw-get.md`.

Status: closed (declined in `platform/httpx`; build it in your adapter).

`internal/platform/httpx` is frozen for every lane of the swarm, this one included. The
contracts open two platform packages to new files (`docstore/global_*.go`,
`redisx/cmd_*.go`) and no others, so `Client.GetBytes` cannot be added from here.

It does not need the shared client. An adapter may use `net/http` directly (archcheck refuses
it only in an API unit), as `internal/adapters/devwebhook` and `internal/adapters/firebaseauth`
do. Put the download in `internal/adapters/githubreleases`, which is yours:

- its own `http.Client` whose transport dials through `safehttp.PublicDial`, so a redirect
  can never land on a private address;
- `CheckRedirect` that follows a `Location` only when its scheme is `https` and its host is in
  the list the caller passed, and copies no request header across origins;
- the body read through a reader capped at `limit + 1` bytes: one byte over is a refusal,
  never a truncated result;
- a test for each refusal against `httptest` servers: a redirect to an unlisted host, a body
  over the limit, a header that must not cross.

Declare the closed list of redirect hosts in the adapter with the two you cite. If a second
unit needs the same download, file a request then and name both callers; a new shared package
is a contracts change, which the coordinating thread carries.
