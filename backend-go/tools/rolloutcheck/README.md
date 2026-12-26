# rolloutcheck

Run from `backend-go` with Go on Linux amd64 or arm64 with system Python 3, or on macOS with
`/usr/bin/sandbox-exec`. `make check` includes this gate.

```sh
make verify-rollout-contracts
go run ./tools/rolloutcheck --bins workerd,listend,maintd --json
go test -race -count=1 ./tools/rolloutcheck/...
```

The executable exits 1 for any FAIL, 2 for usage or discovery errors, and
0 otherwise. Go run and Make can translate nonzero statuses. JSON stdout
is an array of binary rows with status and optional warnings and failures
per column. A filtered run reports only the selected commands.

* **Build** discovers main packages under cmd except the offline batchcompare
  utility. It builds with CGO disabled and fails on any import of testing
  across the dependency graph. The portable listend build cannot verify
  native Opus and Silero.
* **Image** checks stages pinned by SHA-256 digest or at least major.minor,
  final user, COPY and ADD paths, and explicit
  per-command grants in deny-all contexts. Paths starting with backend-go/
  or backend/ use repository-root context. Broad or dynamic local copies
  require review. Secret detection uses filenames and cannot identify
  credentials embedded in arbitrary content. Missing images warn.
* **Startup** runs config and help separately in a temporary directory with
  PATH only, a four-second deadline per invocation and network access
  denied by a native seccomp filter (Linux) or sandbox profile (macOS). Isolation failures fail the check. Add subcommands
  and one-shot jobs in the policy table. Missing config must exit 1 (2 for
  apiddiff and batchreplayd), help may exit 0, 1 or 2, and maintd usage must exit 2.
  Crashes always fail. The pushd startup check warns and skips both calls
  because even `--help` starts its default shadow server. Its `drain`
  subcommand also needs a socket. Build and static checks still run.
* **Logs, probes and metrics** combine startup output with static evidence in
  compiled module files. Text logging, missing standard probe registrations
  and unresolved metric names warn. Known non-omi_ names fail. One-shot jobs
  need no HTTP or scrape endpoints. Static matches cannot prove a handler is
  mounted at runtime. Check live readiness, drain timing, native images and
  log ingestion separately before cutover.
* **Rollout delays** (`ruling: R-20261215-01`) are Go tests over `deploy/`, so `make check`
  runs them: `TestApidStageWindowsAreShort` holds apid's stage window at 15 minutes or less and
  refuses wave stages other than 0, 10, 100 without `physicsClockReason`;
  `TestDeployDocsHaveNoBareHourHolds` refuses a hold over 15 minutes in a deploy or cmd README
  or an apid script unless its paragraph names a `PHYSICS:` clock or a `ruling: R-` ID
  (`TestBareHoldDetector` pins what counts as a hold).
