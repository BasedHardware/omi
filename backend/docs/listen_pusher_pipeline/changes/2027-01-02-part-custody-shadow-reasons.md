# Parts custody shadow: reasons, and uploads of several files (SCA-11601)

Extends the count in [2027-01-01-part-custody-shadow.md](2027-01-01-part-custody-shadow.md). Custody itself, its
switches and the 1% sample are unchanged, and nothing is stored.

**Why.** In the first hours 67% of the sampled refusals were `ineligible`, without saying why. Custody takes only
uploads of one file, and most `session_mismatch` refusals carry several.

**Reasons.** `omi_sync_part_custody_shadow_total{branch,outcome,reason}` now has a closed `reason`, empty for the other
outcomes:

- `ineligible`: `multi_file`, `no_session`, `no_device`, `unbound`, `wal_name`, `wal_format`, `handoff_held`
- `clock_untrusted`: `missing`, `late_1_5s`, `late_over_5s`, `ahead`, `future_end`
- `privacy_refused`: `sync_off`, `sync_unset`, `legal_hold`, `deleted_overlap`, `merged_marker`, `other`

`multi_file` is checked first, so it also covers uploads that another check would refuse. `deleted_overlap` also counts
a full page of deletions, which custody refuses without comparing times.

**Several files.** Every `multi_file` upload is also planned as if custody took it:

- `omi_sync_part_custody_shadow_multi_total{branch,outcome,reason}` counts the upload. One answer lets the phone release
  every file, so one refused file refuses the upload.
- `omi_sync_part_custody_shadow_multi_files_total{branch,outcome,reason}` counts each of its files.
- `omi_sync_part_custody_shadow_gap_total` has a new label `files`: `one` or `many`.

`coverage_byte_match` exists only in this shadow. Custody compares times, never bytes, so it is no proof for custody or
for deleting anything.

**Limits are for the whole upload**, as before: 4 MiB, 10 minutes of audio, 20 seconds, one upload at a time per
process. New: 20 files. The 16 pack reads and 8 MiB of packs were for each part and are now for the upload.

**Firestore reads.** The files share one read-only snapshot for ownership and one for units. They are asked about
together first. Only a refusal is narrowed down, by halves, with at most 8 ownership queries; files left after that are
`budget_skipped`. The account's hold and deletion fences are read once. The posted budget is 0.11M to 1.08M reads a day.

The readout rules and the end date of the first note still apply. Count from the deploy of this change.
