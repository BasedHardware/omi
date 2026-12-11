Folder moves and deletes recorded Home source and feed invalidation writes. This lane owns only the folder fields on conversation documents.

Expose a transaction-scoped conversation mutation that stages the folder patch and its Home writes together. Reuse the conversation adapter's existing invalidation rules and accept a version and an injected ID source so the parity fixture can replay opaque IDs. Keep the deletion fence and the retry semantics of the enclosing transaction.
