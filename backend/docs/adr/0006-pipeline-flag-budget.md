# 0006. A CI flag budget for the pipeline env surface

- Status: Accepted
- Date: 2026-10-25
- Deciders: product owner GO for the architecture-review items (2026-10-25 ~11:40Z, lead ruling `76d3e0`)
- Owner: infra; each scoped package's owner (listed in `config/flag_budget.json`)
- Review by: 2026-11-15 (the review's target: pipeline env names well below today's count after 100%)

## Context

The 2026-10-25 architecture review counted 651 env names read by backend code,
308 of them pipeline-related, and 52 default-off gates. Names accumulated with
no owner or expiry, meanings changed by host, and no one could say which flag
combinations had ever run together.

## Decision

- `tests/unit/test_flag_budget.py` inventories literal env names read
  (`os.getenv`, `os.environ`) under the batch pipeline, transcription routing,
  sync and policy packages (scope listed in the JSON) and compares them with
  `config/flag_budget.json`.
- The reviewed `budget` is the number of seeded and replacement slots, not the
  total inventory size. Derive the inventory size from `len(names)`; owned
  exceptions and registered helper switches also belong to that inventory.
  Do not maintain a separate count field. A new name fails CI unless:
  - another name leaves the surface in the same change, the new entry says
    `{"replaces": "<OLD>"}`, and the old name's `retired` entry records
    `"replaced_by": "<NEW>"` (the budget holds); or
  - the entry carries an `owner` and a `review_by` date (an explicit exception).
    When `review_by` passes, the owner renews it with a reason or deletes the flag.
- A passed `review_by` is reported, not failed (amended 2026-12-02). The unit test
  no longer reads the clock: a date lapses at midnight UTC on `main` and on every
  open branch at once, so the failure blocked changes that did not touch the row,
  and rows were renewed in bulk without an owner review to clear it (1 and 2
  December 2026). The daily `Feature Flag Deadlines` workflow
  (`scripts/check_feature_flag_registry.py`: `FLAG_BUDGET_DUE_SOON` from three
  days ahead, `FLAG_BUDGET_PAST_DUE` after) lists those rows with their owners on
  the deadline tracking issue. The test still requires an owner and a valid date.
- Removing a name moves it to the append-only `retired` ledger
  (`{"on": date, "replaced_by": null}`) and lowers `budget` in the same change.
  A slot given up that way cannot be reclaimed by a later `replaces`.
  `budget` can never exceed `SEED_BUDGET` in the test (165).
- Literal names in positional and `key=` keyword form are both counted
  (`config/policy/guard.py:env_reads`).
- A helper-backed default-on kill switch outside the scoped env surface may be
  recorded as an owned `registry` entry. The flag-budget test verifies those
  entries against `config/feature-flags.yaml`; they do not consume seeded
  pipeline slots.
- Changed-file CI selects the test for any scoped path
  (`scripts/select_backend_unit_tests.py:FLAG_BUDGET_PREFIXES`).

## Consequences

- Growth is visible and owned; shrinkage ratchets.
- Not counted in the scoped env inventory: names read through helpers
  (`serving_for`, kill-switch registry lookups), names computed at runtime,
  and reads outside the scope. Explicit helper-backed default-on kill switches
  can still be listed as owned registry entries. The batch-stage env ratchet
  (`tests/unit/test_batch_stage_env_ratchet.py`) still covers dynamic reads
  under `utils/batch_pipeline`.
- `config/feature-flags.yaml` stays the authority for what each gate means;
  this budget only bounds how many names exist.

## Implemented in

`backend/config/flag_budget.json`, `backend/tests/unit/test_flag_budget.py`,
`backend/scripts/select_backend_unit_tests.py`, `backend/config/policy/guard.py:env_reads`,
`scripts/check_feature_flag_registry.py:budget_deadlines`, `scripts/report_feature_flag_deadlines.py`.
Residual: the ledger is append-only by convention; rewriting a dated `retired`
entry is visible in review but not machine-checked (that would need the base
branch's copy of the file).
