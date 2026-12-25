# A merged conversation owes its notes from the first write

A manual merge stored the merged conversation without a title and relied on the processing pass that
followed. When that pass failed, nothing owed the notes. A v3 card could also say "writing" with no
sweep due. The first write now carries the deterministic minimum title, which stamps the usual
summary debt, or `v3_process_pending` for a v3 card in `writing`. The existing repairs then write
the notes. Nothing changes for a card whose processing failed for good.

A merge asked not to process stores neither, so it still starts no model run. A worker that stops
before the sources are sealed is still rolled back; after that, only source removal resumes.
The summary repair skips conversations older than its age limit; those keep the title only.
