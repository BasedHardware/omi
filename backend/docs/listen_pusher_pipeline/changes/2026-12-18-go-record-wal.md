# Record WAL custody at the external Go boundary

[Record admission](../record-admission.md#durable-live-and-desktop-record-admission-dark)
adds a default-off path for fresh sync-owned WALs and a separate proof for
audio already published by native Go. The two paths never submit the same
live recording as ordinary sync. The Python multipart endpoint still handles
the request.

Repair tags identify existing Python jobs. A retry restores only the original
missing spans under the existing job and content binding. A changed bundle
cannot take a fresh route. Coalescing re-entry also has existing custody.
An enabled enrollment checks the owner's quota entry before changing the pin.
A competing hold checks the pin before writing its member receipt. Groups
accepted before rollout must drain before enrollment. A pre-existing group
already behind a Go pin needs the original handback protocol.

## Firestore budget

Point operations per successful attempt on a direct target, excluding retries,
shared HTTP preflight, archival, checkpoint observation, publication and later
polls. The synthetic tests use strict read-before-write transactions.

| Case | Reads | Writes |
| --- | ---: | ---: |
| Disabled or ordinary fresh targeted upload, incremental | 0 | 0 |
| Sync-owned WAL on a pin, content lookup and final proof | 8 | 0 |
| First external sync enrollment, additional to above on uncached privacy walk | 6 | 2 |
| Native proof, completed and identical | 18 | 1 |
| Native miss after handle comparison | 9 | 0 |
| Replay of that alias under external pin | 14 | 0 |
| Generic targeted Go receipt replay in intake, external settlement on / off | 7 / 6 | 0 |
| Targeted HTTP or mid-admission handback replay, additional privacy check | 5 | 0 |
| Existing receipt repair, incremental over Python repair | 0 | 0 |
| New coalescing hold, incremental | 1 | 0 |
| Existing coalescing drain, incremental | 0 | 0 |

Projected journal receipts omit the Record binding. Before generic status lookup,
the HTTP, restored and existing receipt paths read the requested target and
account in a five-document privacy snapshot
even after WAL rollback. A missing, deleted, redirected or private target cannot
acknowledge the old handle. The ledger lookup adds one read. External settlement
also reads the target once to select the Record handler.

Live Record replay requires the canonical Record content ID and current
privacy generation, including after rollback. An ordinary projected receipt
alone cannot prove live custody. Ordinary sync receipts still identify the
owner and file bundle, so the snapshot verifies the requested target's current
state without establishing historical conversation identity.

The 8 reads include the initial ledger lookup and a second snapshot of the
pin, ledger and five privacy documents. The shared initial authorization and
routing pin lookup are separate. Enrollment reads the owner, content, global
quota and three account documents and writes the external marker and owner.
The native path reads the same seven documents plus the canonical fence and
job twice. Alias replay needs only the two seven-document snapshots.
Each redirect adds two reads per privacy walk. Conflicts repeat the affected
transaction only. See `test_go_record_wal.py` and `test_batch_go_pinned_record_guard.py`.
