# User-data writes

`TestRoutes` checks ownership of method and path. `TestValidation` checks rejected input. See docs/ports/userdatawrite/DESIGN.md for integration boundaries.

The memory-imports unit mounts only POST /v3/memory-imports/batch. See
[the replay instructions](../memories/README.md) for TestMemoryImportsPython.
The recorded owner stays fixed because artifact and run IDs include it in
their hash. Body storage follows MEMORY_IMPORT_BODY_STORAGE_MODE. The handler
retains the existing 4 MiB request bound. When importer_version is blank and
there is no explicit run ID, Python fails while deriving the key and returns
503 before the first artifact. Ingestion persists evidence only. It creates
no search outbox rows.

TestMemoryImportsPython compares the committed evidence, run counters,
Redis changes and memory_created product metrics. Each fresh artifact and
each new run uses a fenced create. A duplicate uses one additional fenced
merge. Preserve this order when retrying a failed batch. A later error
can leave earlier artifacts in place without advancing the run counters.
The product event counts submitted items, including duplicates, after
the run write succeeds. Its daily thresholds are process local.

In the emulator replay, memory-imports-length-100 used 103 Firestore reads
in Go and 3 in Python, including admission. The 100 creates and final run
write each read the deletion marker in Go. Keep this cost in the rollout
estimate. Combining the creates into a transaction would change the stored
prefix on a later failure. See memory-imports-metadata-oversize.
