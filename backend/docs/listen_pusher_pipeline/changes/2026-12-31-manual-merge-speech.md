# Manual merge speech checks

[Manual merge and live audio](../conversation-lifecycle.md#manual-merge-and-live-audio) keeps the
existing admission switch and default. Admission, worker fetch and the check before correction
transfer refuse the whole set if an input holds recording claims, has an applied or waiting cut,
or cannot be read in full. These checks also apply to ordinary conversations and queued jobs.

Durable merges involving a recording-derived card require bounded speech metadata. Each entry
in `external_data.merge_metadata.source_details` has UTC bounds and a `speech` kind of
`ordinary` or `v3`. Repeated merges carry a flat list of leaves with their original bounds and
intermediate `via` IDs. The limit is 500 leaves and 500 distinct origins. Ordinary-only merges
store bounded origins when validation succeeds and otherwise retain the previous format.
Mixed merges roll back if an ordinary part lacks a finish, has zero duration or has speech past its finish.

The worker verifies placement at microsecond precision and checks the saved target with the claims
it would own after transfer. The transaction refuses changed claims. Before transfer, recovery
retracts the provisional target and releases its inputs. After transfer, unsafe cleanup retains
sources for review. An accepted owner deletion still covers those sources.

Readers join touching claims and bound rounding at cuts, unavailable time and other conversations'
claims. Ordinary windows require intact origins and exact bounds. Home batches those checks and
MCP reads the same provenance before showing notes. See the [shared cases](../../../tests/integration/shared-read-rule-cases.json)
and [loopback checks](../../../tests/integration/test_manual_merge_speech_firestore.py).
