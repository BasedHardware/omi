# Summary template language

When a selected template runs with [conversation notes](../conversation-lifecycle.md#keyed-managed-notes),
it receives the output language already resolved for those notes. The transcript context keeps its capture
language. This also applies when the finalizer runs the saved effects callback later.

The independent template preview normalizes the capture tag before constructing the prompt. Missing,
unsafe and automatic tags use the existing English default. Neither path adds a lookup or a model call.
This changes new requests only, with no flag, storage change or backfill. Revert to restore the previous
prompt inputs. The usage-context and cut-card tests cover selection and preview respectively.
