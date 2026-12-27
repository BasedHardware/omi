# Dream release channel

PUT /v1/users/release-channel replaces the signed-in owner's channel and
build together. Omission clears the build. No list, paging, worker or
Postgres state is involved.

| Contract | Test |
| --- | --- |
| Legacy and global serve switch parsing | TestDefaultOff |
| Full-mode selection, admission and deployment exclusion | TestDreamCohortSelection |
| Python responses, validation number types, Firestore and Redis changes | TestDreamCohort |
| Shared control expiry and independent write fence | TestControlExpiryAndDeletionFence |
| Only the exact global control document is readable | TestControlLookupScope |

## Recording

From backend-go, unpack the corpus in a new directory and use the real
Python app with the local emulator. The recorder pins the latest commit
that changed a listed Python source. It uses synthetic identities.
The retry starts with the previous documents and a fresh ID seed.

```sh
cases=$(mktemp -d)
tar -xzf cmd/apidreplay/testdata/dream-cohort.tar.gz -C "$cases"
(cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit dream-cohort --dir "$cases")
archive=$PWD/cmd/apidreplay/testdata/dream-cohort.tar.gz
(cd "$cases" && tar --mtime=@0 --owner=0 --group=0 -czf "$archive" *.json)
scripts/with-redis.sh scripts/with-firestore.sh go test ./cmd/apidreplay -run TestDreamCohort -v
```

## Before traffic

Keep this unit outside deployment selections. A cold write costs at most
three Firestore reads (admission, control, transaction marker) against
Python's five for a new user. A warm switch saves one. With platform
activity the counts are five and seven. With a valid device hash they
are seven and nine. These measurements use routes mode. Full emulator
mode counts activity admissions without writing them. Auth refusals read
nothing. An active deletion marker costs one read in either runtime.

FastAPI checks JSON syntax before auth only for declared JSON media.
The shared shell also checks untyped bodies when JSONBody is enabled.
This unit therefore decodes after admission. On malformed declared JSON
the shell must support FastAPI's strict media handling before rollout.
Verify auth ordering, activity and zero reads on those requests.

Serving needs Firebase verification, the Redis activity
and privacy hooks, and Firestore control, owner, device, deletion marker
and privacy document access. No composite index is needed.
