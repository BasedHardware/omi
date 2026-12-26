# Speakers

The apid registry mounts profile existence and status,
settings read, ignored voices and dismissal through `Mounted`.
Shown and pin remain draft declarations outside that registry.
Run `TestSpeakers` in cmd/apidreplay with Firestore and Redis to compare
responses, activity, pacing and URL cache writes with the Python recordings.
Record again from backend with

```sh
../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit speakers --dir ../backend-go/cmd/apidreplay/testdata/speakers
```

The GCS client uses a loopback server. The replay signer returns the
same synthetic URLs as the Python fixture. Adapter tests cover IAM signing.
The full registry had 130 request-counter series available. Five routes
with 24 shell reasons and two unit reasons use that capacity. Leave URL
and expand with Python until the registry has room.

Read activity requires APID_READONLY_ACTIVITY=on and Firestore write access.
Use a dedicated BUCKET_SPEECH_PROFILES with object get/list, Redis and
workload identity with iam.serviceAccounts.signBlob on itself.
The ignored list batches distinct conversation and deletion lookups in one
tenant snapshot. At ten visible IDs it probes for any marker before
looking them up, as Python does. The Go snapshot also reads the account
marker, as does the dismissal transaction.

## Draft and adapter contracts

| Contract | Test |
| --- | --- |
| Six reviewed policies and deletion gates | `TestReviewedRoutePolicies` |
| Shown input defaults, event timing, and disabled pacing | `TestShownEventAfterStore`, `TestRequestValidation` |
| Dependency and person lookup errors | `TestMetadataAndProfileErrors` |
| Draft replay inputs match the six route declarations | `TestSlice1DraftFixtures` |
