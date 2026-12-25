# v3 multipart transcript lifetime and retirement

The v3 builder publishes the live part set with its checked conversation revision. A changed revision queues
superseded parts under the same conversation and refreshes their timestamps if an ID becomes live and retires again.
The builder excludes backfill-tagged cards from multipart publication so grouped undo keeps its original write budget.
The existing account erasure sweep also covers orphaned retirement markers.

Multipart hydration reuses the parent attempt's 30-second time budget on the wired readers, including deferred builder
hydration, MCP detail, and export. MCP performs a final batched authorization and revision check after fetching parts.
A page whose cursor is already stale at the parent stops before reading children. A timed-out reconcile keeps its
pending source and exact claims.

New multipart bodies, including standard-mode bodies, use authenticated encryption of compressed bytes. The
envelope binds its format, owner and conversation. The binary body adds 28 bytes of nonce and tag per part and
tail. Existing readers in this release also recognize the prior plaintext-byte and encrypted-string encodings.

The lifecycle processor plans Notes identity and applies privacy rules before deciding whether the transcript
changed. A summary-only write preserves the exact current manifest. If speech or speaker annotations change,
the worker plans the account and retirement checks before staging People, part, or conversation writes. Locked,
stale, or over-budget transcript mutations leave the existing manifest and processing obligation intact.
Notes identity commits with staged People mutations add one owner generation write in the same transaction.
This write invalidates cached People data; it adds no read and does not run if the commit stages no People changes.

The writer and reclamation both default off. Writes also require an explicit eligible owner cohort.
Release must verify an exact rollback image set that reads all three encodings for serving, background workers,
and operator paths. Confirm those images or compatible successors serve every relevant role and all older work
has drained before the pilot writes compact parts. An earlier decoder cannot read the compact envelope. Rehearse
disabling publication and reclaiming and restoring the verified image set with compact parts already present.
Reclamation requires a ready collection-group due index and separate Release approval. Disabling the writer stops
new seals; only `CONVERSATIONS_V3_MULTIPART_RECLAIM` stops reclaiming, because a conversation already in parts keeps
retiring parts with the writer off and its queue holds at most 128. Compact parts remain readable at the verified
rollback floor. Since 2026-12-24 an owner's edit, a speaker change, a translation and processing are also saved in
parts with the writer off (SCA-10726): Go stores transcripts in parts from its own setting, so refusing them here left
that conversation read-only and its processing unfinished. The builder still leaves changed speech pending.

One successful supersession adds one marker read and write. The sweep scans one page of at most eight due markers
in timestamp and document order, then attempts at most three transactional reads and 32 deletes per marker, including
the marker itself when the queue drains. It
advances over a full page even if none can be deleted and wraps after a short page. A shared Firestore checkpoint
keeps the position across scheduler instances and restarts. One transaction reads the checkpoint and scans the
page with at most one cursor write. It stores the timestamp and an encrypted document key. A rejected or
unconfirmed discovery commit skips deletions for that run. The cursor only controls discovery and reclamation
still checks the account, live references, and age in each marker transaction. The sweep adds one
bounded discovery query per enabled run. Confirm the document minimum and index-entry charges for the exact query,
including an empty next page, using [Firestore Query Explain](https://firebase.google.com/docs/firestore/query-explain).

The final MCP batch adds at most two document reads to a successfully hydrated multipart detail. The pilot must
report aggregate reads including retries, writes, latency, timeouts, and retirement backlog using existing probes.

This change concerns the v3 projection and read boundary in the [pipeline contract](../../listen_pusher_pipeline.mdx).
The loopback Firestore suite exercises real builder and MCP entry points, ownership races, blocked undo eligibility,
direct part replacement, and bounded sweep behavior.
