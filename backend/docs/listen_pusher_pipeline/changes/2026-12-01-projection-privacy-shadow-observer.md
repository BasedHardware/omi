## Projection privacy shadow comparison

The default-off `bpp_tokenless_owner_shadow` lever samples projection guard outcomes. The initial check for pending ordinary projection is labeled `precheck`. Existing certified guards use `certified`. Both use the existing authorization call, including its verified IDs and follow-up version output. The observer uses immutable copies and the authority snapshot already read by the guard.

The Redis observation cell is scoped to the Firestore database and hashed owner. Its evidence covers the exact requested IDs and verified redirect hops. A complete allowed walk can warm the cell for up to five minutes. A hit never renews the evidence. Only the observer uses this separate Redis namespace.

`omi_batch_pipeline_tokenless_shadow_total{site,outcome}` reports `match`, `authority_changed`, `mismatch` or `unavailable` for a covered candidate. A refusal without enough timestamp evidence to classify the change is `unavailable`. Cache misses do not count as evaluated comparisons. Use both sites for qualification.
