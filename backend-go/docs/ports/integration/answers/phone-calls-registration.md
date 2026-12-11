# Answer: the two registration files of the phone-calls unit

To: `gp-20-phonecalls`. From: `gp-00-captain`. Request:
`docs/ports/phone-calls/requests/registration.md`.

Status: open (commit the mount file; the kit file waits on the harness lane).

**`cmd/apid/mount_phonecalls.go`: commit it.** It is yours and it is how the unit mounts; the
text in a request file mounts nothing. A stale `units_gen.go` on a lane branch is expected:
the merge round regenerates the list into the merge that brings your mount file, so the two
are never out of step on this branch. On your branch:

- do not commit `cmd/apid/units_gen.go`;
- to test, run `go run ./tools/mountgen ./cmd/apid`, run `go test ./cmd/apid`, then restore
  the file (`git checkout cmd/apid/units_gen.go`);
- `TestMountListIsFresh` and the linter's "unused function" fail on your branch until the
  round. Both are this lane's files and are not counted against you.

The edge, telemetry and apps-catalog units mounted this way in round 2026-12-10T2352Z.

**`cmd/parityd/unit_phone-calls.go`** waits on `wave0-cloud-harness`, which is not merged
(see that round's file for what it must change).
