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

The status, headers and body do not change. Attribution labels change in two cases, because the early check never
sees the bytes. Where the hash would find them under an ordinary Go receipt or settled for another recording, the full
route labels the 409 `content_receipt_conflict` or `receipt_status_missing` with no rollover outcome. The early answer
labels it `session_mismatch` with one. Expect those refusals to move between branches in
`omi_sync_upload_responses_total` and to add to `omi_record_wal_handoff_rollover_total`. An open live recording
(SCA-10615) keeps its paced 503 and retry header. Owners in Python custody always take the full route: an earlier
receipt answers them, and only the hash can find it.

**Nothing is remembered.** There is no refusal cache. Every attempt reads the conversation, binding and receipts again,
so a changed or released conversation is never answered from an old refusal.

**Uploads other changes may keep** always take the full route:
- A changed device id fails the device check. `RECORD_WAL_DEVICE_SHADOW_ENABLED` and #29935's save step depend on that.
- `late_session_may_act(uid)` in `config/batch_pipeline_record_wal_handoff.py` is `True` for the 5% of accounts the
  refused-speech count samples (`go_account_selected`) and for the accounts that `late_rollover_upload` admits
  ([late uploads](2026-12-25-late-rollover-upload.md)), and `False` for everyone else. Any change that
  accepts, saves or measures late session-mismatched uploads (#29719, for example) must return `True` there for its
  accounts. They then fall through as `late_session`. The parity tests open #29719's cohort, so a change that starts
  accepting these uploads without updating the hook fails them.

**Reads after the shared gates, per refusal:** 19 plus one per record job before, 10 after, counted over the unit
matrix. A qualifying upload whose binding matches costs one extra read, and a later mismatch ten, or up to 13 with existing receipts.

**Measurements:** the [refused-speech count](2026-12-24-refused-speech.md) measures 5% of accounts pinned to Go. All their
uploads take the full route, so the saving is about 5% smaller until the count ends (2027-01-09 at the latest) or
`RECORD_REFUSED_SPEECH_MEASURE_ENABLED=false`. Then they are answered early with no code change. The rollover
probe selects by content hash, so the early check stands aside while `RECORD_WAL_ROLLOVER_SHADOW_PERMILLE` is set.

**Switch:** `SYNC_EARLY_SESSION_CONFLICT_ENABLED` (ops kill, default on). Set it to `false` on backend-sync to stop
the check. `CAPTURE_CLOCK_PREFIX_PROBE_ENABLED=false` also stops it, before it reads anything, because it needs that
probe (`fallthrough`, `clock_anchor`). **Readback:** `omi_sync_early_session_conflict_total{outcome,reason}`.
