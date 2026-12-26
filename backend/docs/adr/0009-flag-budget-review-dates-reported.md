# 0009. Flag budget review dates are reported, not failed in the unit suite

- Status: Accepted
- Date: 2026-12-02
- Deciders: repository maintainer's request of 2026-12-02 to stop the date-driven failure; ratified by merging PR #27022
- Owner: infra; each scoped package's owner (listed in `config/flag_budget.json`)
- Review by: 2027-01-15 (the last `review_by` in the budget file on the day of this decision)

Supersedes [ADR 0006](0006-pipeline-flag-budget.md). Its context still holds and its
rules carry over below; one rule changes, the one about a passed `review_by`.

## Context

ADR 0006 made `tests/unit/test_flag_budget.py` fail once an owned exception's
`review_by` had passed. The test read today's UTC date, so the failure arrived
at midnight UTC on `main` and on every open branch at once, whatever the change
under test. It did so on 1 and 2 December 2026. Both times the rows were renewed
in bulk without an owner review, only to clear the suite (#26862, #26999): the
failure blocked unrelated work and did not produce the review it stood for. On
the day of this decision the budget file had rows dated on most days of the
following three weeks.

## Decision

- Unchanged from ADR 0006: the test inventories literal env names read under the
  scoped packages and compares them with `config/flag_budget.json`. `budget`
  counts seeded and replacement slots and can never exceed `SEED_BUDGET`. A new
  name needs a `replaces` entry paired with the old name's `retired` record, or
  an `owner` and a `review_by` date. A removed name moves to the append-only
  `retired` ledger and lowers `budget` in the same change. Helper-backed
  kill switches may be listed as owned `registry` entries. Changed-file CI
  selects the test for every scoped path.
- Changed: a passed `review_by` is reported, not failed. The committed-file test
  does not read the clock. It still requires an owner and a valid date on every
  owned exception, and `problems()` still judges a lapsed date when a date is
  passed to it.
- The daily `Feature Flag Deadlines` workflow runs
  `scripts/check_feature_flag_registry.py`, which prints `FLAG_BUDGET_DUE_SOON`
  for rows due within three days and `FLAG_BUDGET_PAST_DUE` for rows past their
  date. `scripts/report_feature_flag_deadlines.py` lists both, with owners, on
  the deadline tracking issue. Neither is an error of the checker.
- When `review_by` passes, the owner renews it with a reason or deletes the flag.

## PR admission (2026-12-22)

The separate `flag-budget-deadlines` manifest check compares parsed rows by
name with the PR merge base. A new or edited exception with `review_by`
before today's UTC date fails. Renew the exception or retire it together
with its code. A row due today still passes. Reordering the file and
changing a different row leave the original deadline alone.

## Consequences

- A lapsed row no longer blocks changes that do not touch it, and `main` does
  not turn red by the calendar.
- An unchanged exception stays on the tracking issue until its owner acts.
  A change to its owner or other metadata requires a current date.

## Implemented in

`backend/config/flag_budget.json`, `backend/tests/unit/test_flag_budget.py`,
`backend/scripts/select_backend_unit_tests.py`, `backend/config/policy/guard.py:env_reads`,
`scripts/check_feature_flag_registry.py:budget_deadlines`, `scripts/report_feature_flag_deadlines.py`,
`.github/workflows/feature-flag-deadlines.yml`.
Residual, as in ADR 0006: the ledger is append-only by convention; rewriting a
dated `retired` entry is visible in review but not machine-checked.
