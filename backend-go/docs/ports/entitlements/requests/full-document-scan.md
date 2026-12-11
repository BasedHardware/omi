# Request a fenced scan for dynamic LLM usage fields

To `gp-00-captain`.

`Tx.ScanChildren` requires a field projection. The LLM usage schema stores feature names as top-level keys, including keys absent from any catalog. R3 and R4 page through IDs after the cutoff and read the matching documents in the same transaction.

Add an explicit full-document mode to `Tx.ScanChildren` with an inclusive document-key lower bound. This would let R3 and R4 preserve the Python result with one paged range scan. Keep the current projection requirement for callers that do not opt in.
