# Slice B1b request: speaker-learning twins for person and speech-sample DELETE

To: Captain, routed to the speaker-learning owner. Gates B1b. Until it is answered, both routes stay in Python.

`DELETE /v1/users/people/{person_id}` and `DELETE /v1/users/people/{person_id}/speech-samples/{sample_index}` write speaker-learning state that Go cannot compute today:

1. **`revoke_person`** (`database/speaker_auto_enroll.py:352-387`) computes `policy.authority_after(owner, {person_id: None})` and `recurring_voices.prepare_retraction(...)` / `write_profiles(...)`, rewrites the owner index on `users/{uid}`, and marks the person `speaker_auto_enroll_revoked`.
2. **`person_pool.remove_sample` / `_materialize`** (`utils/speakers/person_pool.py:157-168`) recomputes the pooled profile after one clip is removed.

Ask: provide Go pure functions with the same inputs and outputs, each with a cross-runtime fixture (Python output bytes = Go output bytes on a recorded corpus). Their callers are `usercontent` transactions. These functions must do no I/O of their own, so that B1b can run them inside one `docstore.Fenced` transaction together with the `legal_hold_deletion_gates/{uid}` read (DESIGN-SLICE-B D3, D4).

Contention (SCA-6131): B1b merges revoke and delete into one transaction and writes `users/{uid}` only when the computed update is non-empty. Please confirm that skipping an empty root write is safe for every reader of the owner index.
