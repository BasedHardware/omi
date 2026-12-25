# Chat session HTTP rules

| Rule | Test |
| --- | --- |
| Missing or null patch fields leave values alone. Explicit false and empty titles reach the store. | `TestDecodeSessionPatchUsesExplicitFalseAndEmptyTitle` |
| Title length counts Unicode code points. Malformed bodies and invalid page bounds produce 422. | `TestDecodeSessionValidation` |
| Session scope takes priority. A reconcile cursor must be a single document ID. | `TestDecodeHistoryValidation`, adapter `TestHistoryOffsetReconcileAndCount` |
| UTC timestamps use the Python wire precision. | `TestTimestampUsesPythonMicroseconds` |
