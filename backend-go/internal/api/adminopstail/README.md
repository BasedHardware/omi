# adminopstail

The unit has no production mount. See [DESIGN](../../../docs/ports/adminopstail/DESIGN.md).

| Rule | Test |
| --- | --- |
| Inventory and exclusions | `TestInventory` |
| Distinct scheduler and ledger scopes | `TestScope` |
| Closed requests, approvals, consent and time bounds | `TestValidation` |
| Content-free technical reports | `TestTechnicalReport` |
| Prompt audiences and order | `TestRollout` |
| Half-hour gate and absent receipt secret | `TestHalfHour` |
| HTTP status, access, response projections and writes | `TestHTTPRoutes` |

## Mobile diagnostics

Device upload requires write admission. Keep the unit outside
deployment selections. See the [recording instructions](../supportadmin/README.md)
for reproducing the synthetic cases.

| Contract | Test |
| --- | --- |
| Device receipt and exact private bundle and ticket index bytes | `TestDeviceDiagnosticsPython` |
| Combined selection and admission | `TestSupportUnitsHTTP`, `TestSupportUnitsOff` |

Device upload requires private object creation in BUCKET_PRIVATE_CLOUD_SYNC.
Grant owner and storage gate reads and access to the Redis rate counter.
The replay checks media types and each object's bytes against loopback
Storage. It inserts a deletion marker at ticket generation to exercise
the write fence, then tests failures of the bundle and index writes
separately. No Postgres data is involved.
