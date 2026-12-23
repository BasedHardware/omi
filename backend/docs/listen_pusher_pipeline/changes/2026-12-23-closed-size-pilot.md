# Keep one closed Home card when inline compression cannot fit

The writer defaults off. Use `CONVERSATIONS_V3_MULTIPART_WRITES=closed` with the transcript size cap and
`CONVERSATIONS_V3_MULTIPART_WRITE_COHORT=uid:<one owner>`. Percentages, wildcards and multiple owners
are ineligible. Boolean opt-in retains its existing broader behavior. The closed
mode never enables reclamation. Only an existing private, completed derived card whose document still
exceeds the hard size limit can convert. Later edits can update the verified manifest.

The [closed pilot](../conversations-v3.md#recording-derived-conversations-v3) leaves planning and inline
compaction in place. A builder can partition a verified oversized transcript without changing the card,
its sources or their claims. Shared, locked, backfilled, open and deleted cards and sources with deleted
spans remain ineligible. An oversized atomic segment or parent still triggers the normal size refusal.
The transaction rejects a source revision change, even a speech append. It checks each source again
for completed status, private visibility, hidden or quarantined state, pending audio removal, locks
and backfill markers. Pilot publication requires one transaction to keep these checks valid until
the final claim and pending writes. A rejection preserves pending work. No additional queries determine
eligibility. The existing writer stores one child per sealed part and the tail in the parent. A cold
detail read must load those children.

[Loopback tests](../../../tests/integration/test_v3_multipart_transcript_firestore.py) cover both
protection levels, speaker edits, legacy list-shaped transcript data after writer rollback, changed
claims, a deleted target and a partly deleted source. [Admission tests](../../../tests/unit/test_v3_multipart_document_size.py)
cover mode selection and card exclusions.

Keep the writer off until the [reader and rollback prerequisites](2026-12-01-v3-multipart-retirement.md)
are verified, including the operator paths. Switching off leaves existing manifests readable by those
readers. Transcript-changing writes may wait while disabled. Monitor reads, writes, latency, retirement
backlog and the actual Home result before considering wider admission. This pilot cannot select a percentage.
