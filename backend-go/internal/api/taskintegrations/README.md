# Task integration API

Own the eight HTTP routes in Slice 1. Parse the Python request and Firestore record shapes, then calculate stable IDs and request hashes. This package does no I/O.

| Contract | Verification |
| --- | --- |
| Identical bytes for receipt hashes across runtimes, including null defaults, Unicode, offsets and floats | `TestRequestHashesAndNormalizedFieldsMatchPython` |
| Three GETs have access only to the read port | `TestOnlySideEffectFreeGETsUseReadCapability` |
| FastAPI issue messages and JSON character offsets | `TestValidationDetails`, `TestBadJSONPositionsCountCharacters` |
| Read-only mounting rejects all five mutations and admits the three GETs together | `TestMountReadOnly` |
