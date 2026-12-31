# A Cohere GPU lane for five vendor languages, dark

Go Batch uploads in `ja`, `ko`, `zh`, `ar` and `vi` always start at Soniox or Modulate, because Parakeet cannot serve
them. `workerd` can now give them to a dedicated Cohere GPU pool first (SCA-11819).

| | Before | With the lane on |
|---|---|---|
| Vendor choice | Python | Python, unchanged. It becomes the fallback |
| First send | The vendor | The Cohere pool, on its own queue route |
| Pool dark, down, failing or behind | n/a | The vendor, at most 5 minutes later |
| Parakeet routing, pool and HPA | | Unchanged |

Transcripts also lose the spaces between Chinese and Japanese words: Cohere times each character on its own, and the
segment builder joined words with a space. Hangul, Latin and mixed boundaries keep theirs. This part is not behind the
flag and applies to every recognizer.

**State:** off. No `batch_cohere_lane` rule exists, migration 031 is manual, and no pool is deployed.
Contract, turn-on order and rollback: [runbook](../../runbooks/batch-vendor-routing-capacity.md#cohere-gpu-lane).
