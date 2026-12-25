# Diagnose a signed rollover refusal (#29267)

On both upload routes, the existing `sync_upload_decision` record for a
final 409 with `rollover=s1_not_attested` can include `s1_proof`. It reports
the first failed check in the [signed replay](2026-12-22-rollover-legacy-s1.md).

* `ineligible_jobs` means a committed job failed packet-check preconditions.
* `chunks_only` means the source tables contained chunk paths and no raw
  paths. Other failures to derive raw slices give `missing_raw_slices`.
  `attestation_mismatch` means the derived slices differ from the intake.
* `missing_placements` means alignment did not place every packet. A byte or
  timing difference can already prevent alignment.
* For placed packets the checks run in order, reporting `not_covered`,
  `source_mismatch`, `nonunique_source`, `packet_mismatch` or `timing_gap`.
  `ambiguous_session` means the packs lack a single nonempty capture session.

A missing field gives no diagnosis. The existing response attribution switch
controls the log. No new reads, counters, deadlines or eligibility changes.
[Multipart tests](../../../tests/unit/test_sync_upload_decision.py) exercise
both routes. Verify a fresh signed refusal by trace and revision before
drawing conclusions about a recording. Retries count as separate attempts.
