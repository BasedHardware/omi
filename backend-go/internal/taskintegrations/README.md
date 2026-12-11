# Task integration models

Parse the Python request and Firestore record shapes, then calculate stable IDs and request hashes. This package does no I/O.

| Contract | Verification |
| --- | --- |
| Identical bytes for receipt hashes across runtimes, including null defaults, Unicode, offsets and floats | `TestRequestHashesAndNormalizedFieldsMatchPython` |
