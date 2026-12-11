# Conversation read oracle

The staged Go code is a storage reader. Three Firestore emulator tests cover
tenant isolation, account deletion, tombstone precedence, old documents,
standard transcript formats, and refusal of locked and unsupported rows. The
standard compressed fixture comes from the Python writer fixture in
`internal/adapters/conversations/testdata/python_wire.json`.

| Adapter path | Firestore document lookups per transaction attempt | Writes and paid calls |
| --- | --- | --- |
| Active tenant, no tombstone | 3 | 0 |
| Tombstoned conversation | 2 | 0 |
| Deleting tenant | 1 | 0 |

These are code-path counts. The shell gate and any transaction retries would
add reads. HTTP reference costs and Go parity scores require the mounted unit.
The revision-movement case for multipart transcripts and the folder corpus
remain pending.

A scratch Go build overlay removed only the adapter's tombstone refusal.
`TestReadDetailDeniesTombstonesAndOtherTenants` failed at the tombstoned-row
assertion with the emulator running. The unchanged source passed the same test.
This measures the adapter's custody check. The harness mutation suite requires
a registered conversation unit.

## HTTP corpus

The recorder validated 51 case inputs. It recorded the standard detail case through
Python `02637f6a4fba`: HTTP 200, five Firestore reads, zero writes, zero LLM calls.
The other 50 cases are candidate inputs without expected outcomes. The comparator
self-test detected all 16 injected differences across its three self-test fixtures.
The lane replay stopped before comparing any Go response.

```
PARITY unit=conversations-read score=0.00 passed=0 total=1 failed=0 errors=0 unexplained=0 cost_over=0 rules_uncovered=0 stale=0 executed=0 comparisons=0 python=02637f6a4fba harness=049b3878203c
```

`make parity` and `make parity-mutate` both exited at corpus validation (one recorded
case against the 50-case floor). The harness generated 20 mutants and executed zero.
