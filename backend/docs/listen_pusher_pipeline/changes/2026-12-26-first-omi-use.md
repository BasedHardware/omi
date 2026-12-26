# The pairing date and the first Omi recording are two dates

**What changed.** The pre-pairing check compares a recording without a trusted clock with a date of the account.

- The first pairing write also stores `users/{uid}.first_omi_use_at`: the start of the account's oldest Omi recording
  with a trusted clock, when it is older than the pairing (300 oldest rows, source, times and clock marks only).
- A recording that arrived within 24 hours after a pairing is compared with that pairing, also when it is a second Omi.
- Any other recording is compared with the first use, or with the first pairing date when no first use is stored.

`PairingDates` in `backend/models/pre_pairing_quarantine.py` holds the rule. Go has it in `batchconv/quarantine.go` for
new recordings and in `disclosure/pairing.go` for reads. All three are tested against
`disclosure/testdata/pairing_dates.json`. `workerd` and `apid` need a new version; until then Go compares as before.

**What did not change.** `first_device_paired_at` and `paired_pendants` keep their values, so the free transcription
window does not move. Marked recordings stay marked. No stored account or recording is changed.

**Do not add a deletion policy on `pre_pairing_quarantine_expires_at`.** The field is stored, but no Firestore TTL policy
may use it, and the activation command in the text of #28822 must not be run.
