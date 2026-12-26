# Screen frames API

| Rule | Test |
| --- | --- |
| Mount the 17 direct routes with a single public screenshot audience. | `TestUnitMountsDirectRoutes` |
| Bound, re-encode and strip metadata from accepted upload images. | `TestCanonicalImageVerifiesAndBoundsDecoding` |
| Store UTC milliseconds and apply same-day bounds. | `TestTimestampNormalizationUsesUTCAndFloorsMilliseconds` |
| A summary lookahead is a truncation signal. Device coverage describes observed data. | `TestSummaryLookaheadAndUnknownDeviceCoverage` |
| Sync accepts Python field names and gives explicit desktop aliases precedence. | `TestSyncRowPythonAliases` |

## Screenshot HTTP replay

The parity tests exercise apid without a frame bucket. They cover owner and public reads, settings
validation and persistence, sharing, empty deletes and refusal paths.
Keep public rendering with configured storage and adjudication on Python.

```sh
cd ../backend; ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --jobs 3 --unit screen-frames --dir ../backend-go/internal/api/screenframes/testdata/parity
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test ./cmd/apidreplay -run TestScreenFrames
```

## Approved owner screenshots

A full server with BUCKET_SCREEN_FRAMES and Redis uses its attached identity
for IAM signBlob and GCS. The signer is bound only to owner rendering, including
the results of sharing PATCH and both DELETE routes. Keyframe upload and public rendering have
separate dependencies. Signatures last one hour. Cached signatures are reused
down to 900 seconds and the shorter expiry of the two variants is returned.

Owner reads scan up to 200 frame documents and use the parent snapshot for
all three state fields. A bounded scan of five cleanup receipts runs inline
with a three-second budget. Deletion of a completed receipt is fenced on its
recorded owner and checks the original update time. Python schedules the
drain on its storage executor. Public discovery uses a bounded group lookup
and refreshes the derived Redis hint after checking the owner.

Both deletes require object deletion permissions, including access to the
other environment when available. Bulk deletion records a cleanup receipt
on a failed foreign removal. Single removal reranks survivors and backfills
their protection level. Both advance the environment revision and invalidate
the privacy window. The 200-row bound also applies to deletes. Bulk removal
rereads each version in a fenced transaction before removing metadata.

TestApprovedFrames uses loopback GCS and IAM endpoints and compares response
URLs, cache values and TTLs, cleanup requests and the final Firestore state.

```sh
cd ../backend
../backend-go/scripts/with-firestore.sh ../backend-go/scripts/with-redis.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/internal/api/screenframes/testdata/record_approved.py
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race ./cmd/apidreplay -run 'TestApprovedFrames|TestScreenFrames'
```
