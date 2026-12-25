# Batch decision comparator

`Record` is the batch-decision/v1 wire contract. `Encode` returns an RFC 8785
record without a line terminator. Stream writers append one LF per record.
Numbers used as dynamic leaves should be decoded with `UseNumber`.
Seconds are strings with three fractional digits. Missing optional bag entries
are omitted. The reason and edit slots are nullable. An external interval is
null or a two-element array of upload-clock seconds.

`testdata/golden/*.events.json` are arrays of objects with `record` (the wire
object) and `canonical` (the expected UTF-8 JSON string, without LF). RIG-PY can
encode each record and compare with `canonical.encode("utf-8")`. Fixtures cover
all boundaries, UUID-like and numeric tokens, optional fields, and JCS ordering
and escaping. `TestGoldenRecords` checks the same bytes from Go.

| Rule | Verification |
| --- | --- |
| Closed, case-sensitive wire schema and exact JCS bytes | `TestClosedDecisionSchema`, `TestGoldenRecords`, `TestJCSNumbersAndUnicode` |
| Issuance-order tokens, scoped relationships, and side-local clocks | `TestTokenRelationships`, `TestSyntheticSameImplementation`, `TestOwnerTokensFollowUnitCaptureOrder` |
| Strict edits, order, status, speech, paid calls and receipt mutations | `TestComparatorMutations`, `TestSwappedCommitsAndStrictCheckpoints` |
| Exact numbers and JSON Pointer presence | `TestDiffCore` |
| Half-even decimal seconds, owner digest key and speaker defaults | `TestDecimalSeconds`, `TestOwnerDigestHKDF` |

`Compare` uses case, owner, subject, boundary, and logical sequence as the
join key. It also accepts Python/Python and Go/Go streams. Emitters set
`shared.checkpoint` to the same script checkpoint identifier on both sides
when sending checkpoint observations and supply a stable logical sequence
for corresponding decisions. Paid requests compare as owner and
checkpoint multisets keyed by operation, service, upload target, interval
and audio seconds. Ordered edit and segment arrays preserve order.
Patch field names compare by membership, with each omitted field a strict
difference. `TestConversationPatchMembershipKeepsMissingFieldsStrict`
also verifies that adding a field does not shift unrelated differences.
Clock witnesses use `instant.issued_at` with `expires_at` or `due_at`,
and optional paired `started_at` and `finished_at` bounds. Missing
absolute witnesses and relational clocks are reported as insufficient
evidence. A replay emitter reports unattributed committed writes via
`evidence.unattributed_writes`. Field values, join keys and evidence payloads
are omitted from serialized reports. Comparator attribution share is null
without independent attribution data.

Metered decision records can attach `evidence.firestore` with `reads` and
`writes` for the same prepared input as their counterpart. Comparison rejects
one-sided cost evidence and counts each operation over the 5% allowance as
a gap. Final-state qualification requires the same counters on both snapshots.

## Record-replacement replay oracle

`testdata/record/golden.json` holds Python replay-oracle cases for
provisional-record replacement. `testdata/record/generate.py` writes them
(run it with `backend/.venv/bin/python` from the product checkout). Each step
holds the replacement span, the decoded prepared input, Python's plan and the
per-part Firestore reads and writes. `CompareRecordReplacement` compares two
plans field for field and keeps missing and null distinct. Timestamps compare
as instants. Each operation may exceed Python's count by at most 5%.

| Rule | Verification |
| --- | --- |
| The oracle covers provisional replacement, manual End, partial preservation, held sibling, restore-pending discard, automatic-discard revival and terminal-empty receipts | `TestRecordOracleCoversReplacementSemantics` |
| A field, transcript, survivor or instant difference, or a read over budget, is a gap; one-sided counts are an input error | `TestRecordReplacementComparatorMutations`, `TestRecordReplacementInstants` |
| Go matches every case | `TestRecordReplacementPythonParity` (in `internal/adapters/batchconv`) |
