# 2026-12-25: the speaker step finds pieces that Go Batch transcribed

- **What broke.** Since Dec 23 every account is on Go Batch. Its lines carry the same `final:batch:<key>` scope as
  Python's, but their jobs live in `workerd`, not in Firestore. The speaker step found `no_job` and named nobody.
  Go also created conversations without `private_cloud_sync_enabled`, which this step reads as off.
- **Now** `read_unit_references` asks `workerd` (`POST /internal/batch/session-evidence`) for the units Firestore has no
  job for, once per conversation. `utils/batch_pipeline/go_units.py` turns the answer into the same reference that a
  Python unit has, so matching, thresholds and the five-second floor do not change.
- **Checks kept.** Owner, published conversation, deletion, privacy generation, cloud sync and expiry are checked before
  audio is read, before it goes to the voice model and before a name is written. Those re-checks ask for all Go pieces
  of the card in one call. The one before the voice model may be up to 2 seconds old; the later ones are always new. No answer on a re-check counts as a refusal.
- **`workerd` down or too old:** the units count as `no_job`, as before, and notes do not wait.
- **The flag.** Go writes `private_cloud_sync_enabled: true` when it creates a conversation. The same transaction refuses
  an owner whose sync is off. As for Python Batch conversations, the flag also permits voice learning.
- **Live speech first.** The Omi flag store rule `go_unit_speaker_checks` admits accounts, and its payload
  `{"running": N}` caps how many of these voice checks run at once over all services (`go_unit_slots.py`). Changes need
  no deploy. No rule means no lookups. A wait for a slot longer than 2 seconds is followed by a new privacy check.
- **Metrics.** `omi_go_unit_evidence_total{outcome}` (`held`: outside the rollout) and `omi_go_unit_slot_waits_total`.
- **Order.** `workerd` first. Then the rule at 10%. Either side alone behaves as before.
- **Line numbers (2026-12-26).** Go gives each word without length its own line; Python joins them. Python now numbers the
  lines of a Go piece as Go does. Before, every later line in that piece was refused. Rollback: revert.

Older conversations are not changed. Their repair is separate work.
