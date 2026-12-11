# Users Slice 2 cross-lane requests

- **A1 — account authority owner.** Provide `SetPrivateCloudSync(ctx context.Context, call apix.Call, enabled bool, opID string) error`, in parity with `database/speaker_auto_enroll.py:208` plus `database/batch_account_authority.py:60`. The call runs one fenced transaction that does four things:
  - writes the consent bit;
  - increments `speaker_auto_enroll_privacy_version`;
  - when `not auto_enroll.retained(following)` (`utils/speakers/auto_enroll.py:40`: sync *and* `save_other_voice_profiles` strictly `True`), clears the people pools, the owner index and the recurring-voice index. This can happen on an opt-in too, not only on an opt-out;
  - writes the account epoch, the owner document, the head and the receipt.

  It honours `BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED` exactly as Python does, including the uncertified legacy-projection branch when the switch is off (`speaker_auto_enroll.py:244–262`). It creates a missing user document (`merge=False`). It does not start a purge. It refuses an erased account. See the A1 gate in `DESIGN-SLICE-2.md`. After the commit it sends the owner-privacy push (`batch_go_privacy.py:147`) and, on opt-out, triggers the Python transcript scrub. The port must be the single certified writer of that transaction. Users 2a-1 blocks on this port.
- **N1 — user-notifications owner.** Provide a durable `TrainingSubmitted(ctx, uid)` dispatch, in parity with `utils/notifications.py:570`. It uses the Firebase Auth display name, falls back to the email local part and then to "there", and must never fail the caller. Users 2a-2 blocks on N1 and A1.
- **R1 — recording lifecycle owner.** `DELETE /v1/users/store-recording-permission` (`routers/users.py:675`) stays in Python. Any Go port needs a fenced `false` write before the `{uid}/` bucket purge and the empty-prefix proof (`utils/other/storage.py:581`).
- **P1 — app (privacy settings) owner.** `GET /v1/users/migration/requests` scans with no upper bound (`app/lib/backend/http/api/privacy.dart:81`). The Go port keeps the current wire format. Paging needs a client change, which is owned by the app.
- **M1 — data-protection owner (Python).** The migration writers stay in Python, at `routers/users.py:1090`, `:1148` and `:1183`. Moving them to Go would need a single Go codec owner covering transcript multipart, match scores, open-loop extractions, speaker assignments, photos and priors. That move would be a separate design. Private notes are on SCA-8351.
