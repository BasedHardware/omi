# The pairing date and the first Omi recording are two dates

**What changed.** The pre-pairing check compares a recording without a trusted clock with a date of the account.

- After a pairing-state call the server looks up when the account's first Omi recording with a trusted clock started
  (300 oldest rows; source, times and clock marks only) and stores it as `users/{uid}.first_omi_use_at`, with the time
  of the look as `first_omi_use_checked_at`. It runs beside the answer, so the app does not wait.
- A recording that carries a quarantine mark, or that arrived more than a day after it started, is not a first use.
- A look that fails or finds nothing stores nothing and may run again after an hour (Redis `first_omi_use:look:{uid}`).
- A recording that arrives after `first_omi_use_checked_at` is compared with a pairing when it arrived within 24 hours
  after it, also when that is a second Omi. Any other one is compared with the first use.

**What did not change.** A recording that arrived before `first_omi_use_checked_at`, or has no arrival time, is compared
with the first pairing date as before, on writes and on reads. The same holds for an account without the two fields.
`first_device_paired_at` and `paired_pendants` keep their values, so the free transcription window does not move.
Marked recordings stay marked.

`PairingDates` in `backend/models/pre_pairing_quarantine.py` holds the rule. Go has it in `batchconv/quarantine.go` for
new recordings and in `disclosure/pairing.go` for reads. All three are tested against
`disclosure/testdata/pairing_dates.json`. `workerd` and `apid` need a new version; until then Go compares as before.

**Personal data.** Both fields are on the account record: account deletion erases them with it, and the data export
carries them in `profile`.

**Do not add a deletion policy on `pre_pairing_quarantine_expires_at`.** The field is stored, but no Firestore TTL policy
may use it, and the activation command in the text of #28822 must not be run.
