# Action-item vector effects

The [route design](../action-items/DESIGN.md) describes admission and the durable job.
The optional Pinecone adapter has no production binding.

## Implicit state

The index uses namespace `ns4`, IDs of the form `<uid>-ai-<item>`, and Unix seconds
for creation time. Queries request metadata and keep matching owner IDs with scores
of at least 0.3. An injected embedder receives an operation ID and the text.

## Crash and race table

| Interruption | Recovery |
| --- | --- |
| Embedding fails before upsert | The worker receives an error and can retry the same operation ID. |
| A batch fails after some writes | Reconciliation reads current state under the guard and replaces or deletes the same vector IDs. |
| A lease has ended | Reconciliation refuses the call before asking for an embedding. |

Before enabling writes, the deployment must provide the owner deletion fence for
late remote commits and an embedding source that honors operation IDs.
