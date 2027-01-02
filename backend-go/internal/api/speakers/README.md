# Speakers Slice 1

The original Unit declaration remains the draft fixture target. Mounted selects
the ignored voices and preference reads, speech profile status and samples,
person pinning and removal, and the shown and dismiss actions. Dismiss increments on each request, including retries. Status
uses a cached signed URL only with at least 900 seconds remaining.

| Contract | Test |
| --- | --- |
| Six reviewed policies and deletion gates | `TestReviewedRoutePolicies` |
| Shown input defaults, event timing, and disabled pacing | `TestShownEventAfterStore`, `TestRequestValidation` |
| Dependency and person lookup errors | `TestMetadataAndProfileErrors` |
| Draft replay inputs match the six route declarations | `TestSlice1DraftFixtures` |

## Python replay

TestSpeakers exercises the original five routes. See the
[write and sample replays](../../adapters/speakerstore/README.md#owner-writes-and-sample-access)
for the other seven. GCS metadata goes
to a loopback server and the signer returns the same fixture URLs as
Python. The archive includes inputs and Python results, including the
second dismissal seeded from the first response's stored state.

With the Firestore emulator running and FIRESTORE_EMULATOR_HOST set, run
from backend-go. Use the same commands with owner-recaps or owner-people.

```bash
unit=speakers
cases=$(mktemp -d)
archive=cmd/apidreplay/testdata/$unit.tar.gz
tar -xzf "$archive" -C "$cases"
(cd ../backend && PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit "$unit" --dir "$cases" --jobs 3)
(cd "$cases" && tar --sort=name --mtime=@0 --owner=0 --group=0 -cf - *.json) | gzip -n -9 >"$archive"
./scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run 'Test(Speakers|OwnerRecaps|OwnerPeople)'
```

The speaker unit has no deployed selection. A future selection needs
activity recording, Redis, BUCKET_SPEECH_PROFILES, object get/list and IAM
signBlob. Dismiss needs explicit write selection and fenced document writes.
