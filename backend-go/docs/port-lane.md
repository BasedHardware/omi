# Port lane guide: the parity loop

One number says how close a Go draft is to the Python it replaces: `make parity UNIT=<unit-id>`.
Python recorded what it did for each case; the runner drives your draft from outside
(`cmd/parityd` over loopback, the Firestore emulator over REST) and compares. Nothing you
write can change how that is measured.

## The loop

```bash
cd backend-go
make cloud-doctor                  # tools, services, credentials, whether your diff stays in one unit
make parity UNIT=<unit-id>         # the score; run it after every change
make parity-mutate UNIT=<unit-id>  # do the cases notice a broken draft? (slower; before you report)
make cloud-check                   # make check with Postgres, the emulator and Redis required
```

Your unit's row in `parity/units.json` lists what you may write (`go_paths`), the Python it
ports (`python_sources`), its routes, its rule ids and its case floor. Mount the unit from
`cmd/parityd/unit_<unit-id>.go`: one `var _ = register("<unit-id>", func(k *Kit) (Mount, error) {...})`,
wired from the `Kit` (`k.Docs`, `k.Redis`, `k.Clock`, `k.IDs`, `k.Providers`, `k.Faults`); a
unit built on `apix` returns `k.Serve(unit, deps)`. `unit_pilot.go` is the worked example.

## Add a case, then record it

1. Write `parity/corpus/<unit-id>/<case-id>.json` with `schema` (`parity-case/v1`), `unit`,
   `id` (the file name), `rules` (the rule ids it proves), `given` (`clock`, `id_seed`,
   `firestore` documents in REST `fields` form, `redis`, `providers`), `when` (`method`,
   `path`, `query`, `headers`, `json`), `normalize: []` and `then: null`. Every value is
   invented: `uid-test-…` ids, no real text. Authenticate with
   `Authorization: Bearer apitest-admin-key-0123456789abcdef<uid>`.
2. `make parity-record UNIT=<unit-id> [CASE=<case-id>]` runs the Python app on the emulator
   and writes `then`, `python` and `MANIFEST.json`. Only the recorder writes `then`.
3. `make parity-rerecord UNIT=<unit-id>` must print `differing=0`. A case that records
   differently twice is not deterministic: fix its `given` or drop it and say so.

A provider call with no matching `given.providers` row answers 599 on both sides, so an
unplanned call fails the case instead of reaching anything.

## Read the output

```text
FAIL <case-id> rules=<ids> /firestore_after/users~1uid-test-1~1memories~1m1/fields/tags missing
PARITY unit=<id> score=0.84 passed=42 total=50 failed=8 errors=0 unexplained=31 cost_over=1 rules_uncovered=0 stale=0 executed=50 comparisons=1834 python=<sha12> harness=<digest12>
```

A `FAIL` line is the case, its rules, the first differing JSON Pointer inside `then`
(`~1` is `/`) and the kind: `missing`, `extra`, `value`, `type`, `status`, `effect_missing`,
`effect_duplicated`, `effect_order`, `cost_reads`, `cost_writes`, `cost_llm`. Every
difference of every case is in `.parity/<unit-id>/failures.md` and `report.json`.

| Field | Meaning |
| --- | --- |
| `score` | `passed / total`; `total` is the manifest's case count |
| `errors` | cases that could not run (exit 2) |
| `unexplained` | differences other than cost, over all cases |
| `cost_over` | cases where Go read or wrote over 5% more than Python, or called an LLM more or with more prompt bytes |
| `rules_uncovered` | rule ids of the unit that no case names |
| `stale` | 1 when `python_sources` changed since recording: record again and read the diff |
| `executed`, `comparisons` | cases run and leaf values compared; `executed` must equal `total` |
| `python`, `harness` | the Python commit recorded from and the digest of the frozen harness paths |

Exit 0 only at score 1.00 with every other count 0 and `total` at or above the case floor;
1 for differences; 2 when the run itself is not valid. `SETUP`, `STALE`, `UNCOVERED`,
`FLOOR` and `SURVIVED` lines say why.

A difference you believe is right in Go and wrong in Python is not yours to settle: name it
in your report with its case id. A case may list a rule from `parity/normalize.json` in
`normalize` (server timestamp, generated id, 422 wording); nothing else is ever ignored.

## What a lane may not touch

`go run ./tools/parity lanecheck -base <ref> -head <ref> -unit <unit-id>` runs at merge and
refuses a diff that leaves the unit's `go_paths`; changes `tools/parity/**`,
`tools/mutate/**`, `tools/archcheck/**`, `parity/normalize.json`, `parity/mutations.json`,
`parity/units.json`, `scripts/**`, `Makefile`, `.golangci.yml`, `go.mod`, `go.sum`,
`cmd/parityd/main.go`, `backend-go/parity/port_goldens/**` or `.github/**`; touches another
unit's corpus; edits or deletes a recorded case's `then`; adds `expect_go`, `t.Skip`,
`//nolint` or a build tag; or lowers the manifest's case count. Need one of those changed?
Write `docs/ports/<unit-id>/requests/<name>.md`.
