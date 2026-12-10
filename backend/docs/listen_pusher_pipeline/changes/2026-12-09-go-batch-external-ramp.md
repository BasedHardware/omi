# External Go Batch cohort

SCA-7612 adds the `prod` runtime `go-batch-bucket-percent` control. The shared
ramp reader caches it for 30 seconds. Missing or failed reads close external
admission. Step 0 continues to use its one-UID secret and its original budget.

An eligible ordinary batch upload can enroll its owner after the Python custody
and privacy checks. Enrollment requires dark legacy intake, the transactional
account authority writer, and workerd readiness. The first enrollment checks
the exact upload receipt in the pin transaction. Existing Python receipts keep
their owner. Established external owners use one additional edge pin read per
upload and no per-unit pin reads. An out-of-bucket owner adds no edge pin read.

After serving adopts an explicit 0%, an external owner retry uses the Python
ownership fence to start handback. Workerd serializes the seal against incoming
appends and rejects the sealed epoch. It waits for accepted session work to
settle and for publication and summary dispatch to finish. It then pages the
original sync-content-to-Go-handle receipts into the Python ledger. Until that
copy finishes, the pin stays parked. An already parked owner can finish
handback even after the ramp increases again. The Step 0 UID is excluded
from these transitions.

Multipart uploads acquire Go custody atomically when the final part completes
the manifest. A seal between parts leaves the phone responsible for retrying
its original upload. Uncommitted staged objects are collected through the
existing workerd privacy purge loop. Privacy projections and notices follow
the durable Go custody marker even if the account authority writer is off.

Enable the control only after the protected Step 0 and erase-barrier gates,
serving reader adoption, and workerd schema migration. The guard reports
serving adoption of zero separately from owner handback.

Workerd exports intake RPC outcomes, successful completed units, session
publication and summary-dispatch attempts, and the existing Firestore operation
counts. Its PodMonitoring target carries the pinned image revision. Summary
delivery exports Go Batch closed-to-summary observations at the durable summary
boundary. Backend intake also exports attempted custody handbacks separately
from the runtime percent gauge.
