# 2026-12-25: a late part whose unit rows are gone

- An upload receipt and its unit rows expire separately, and a legal hold can keep the receipt longer. When a phone
  sent a late part after a unit row was gone, Python answered `coverage_check_failed` without a time limit and Go
  answered unavailable, which pauses every upload of the account.
- Both now answer as if the receipt had expired too: `record_jobs_missing`, and in Python the final 409 once the audio
  is an hour old. The phone keeps its copy.
- One missing unit is enough. The units that are left cannot prove the whole recording, so they release nothing.
- A unit of another owner or privacy generation, or an erased one, keeps the answer it had. Admission writes the
  receipt and all units in one transaction, so a new recording never looks like this.
- A unit's row lives at least 45 days after admission. A row missing earlier was lost, and a cancelled upload has its
  rows erased on purpose: both keep the answer they had.
