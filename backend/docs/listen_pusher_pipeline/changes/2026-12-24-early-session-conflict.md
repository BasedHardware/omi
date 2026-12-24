# Answer a certain session mismatch before staging the upload

An upload over an hour old whose recording session is bound to another conversation is refused
`409 record_capture_conflict` on every retry. The route staged the files, hashed them and read about 27
documents first. In the six hours to 2026-12-24 23:20Z there were 576,000 of these refusals. About 92% carried the
`skip_target` label that batch intake produces, and Go took 97% of accepted intakes, so most of them are expected to
qualify. The counter below measures the real share.

`utils/batch_pipeline/early_session_conflict.py` now runs after every admission gate and before staging. For an
owner in Go custody, one read-only snapshot checks the binding, owner pin, account and conversation privacy, the
Record row, and any receipt that could change the answer. A probe then rules out a repaired
capture clock. Any hit, other state or error takes the full route.

The status, headers and body do not change, and neither do the refusal's attribution labels. An open live recording
(SCA-10615) keeps its paced 503 and retry header. Owners in Python custody always take the full route: an earlier
receipt answers them, and only the hash can find it.

**Reads after the shared gates, per refusal:** 19 plus one per record job before, 10 after, counted over the unit
matrix. A qualifying upload whose binding matches costs one extra read, and a later mismatch ten, or up to 13 with existing receipts.

**Measurements:** the 1% refused-speech sample never covered Go-custody owners, so it is unaffected. The rollover
probe selects by content hash, so the early check stands aside while `RECORD_WAL_ROLLOVER_SHADOW_PERMILLE` is set.

**Switch:** `SYNC_EARLY_SESSION_CONFLICT_ENABLED` (ops kill, default on). Set it to `false` on backend-sync to stop
the check. **Readback:** `omi_sync_early_session_conflict_total{outcome,reason}`.
