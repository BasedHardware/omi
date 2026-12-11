# Slice A oracle

The lane was measured on Round 12 integration commit `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`. The recorder ran the Python app against loopback Firestore with synthetic data. The manifest identifies the watched Python sources at `fbbdf09155dea51e52ac776018e7496a9eac7e4d`. The Go replay used harness digest `58981b0b233a`.

The 30 cases cover all 15 registered methods and paths. They include a cleared chat rating with app and session metadata, timezone default seeding with an existing opt-out, recap search across several records and within highlights, removal of the Redis share index for a private recap, and creation and readiness of a person. Validation cases cover a malformed speech option, negative profile data-source counts, and desktop counter limits. An absent-owner heartbeat verifies the first Home policy invalidation and privacy memo. The harness's generated-ID rule pairs opaque feedback, person, and policy IDs while comparing their references and document contents.

| Check | Result |
| --- | --- |
| Python recording | 30 recorded, 0 failures |
| Python reverse recording | 31 files identical, including the manifest, 0 differences |
| Comparator self-test | 148/148 detected across 33 cases, 8/8 token checks |
| Standard Go replay | 1.00 (30/30), 588 comparisons, 0 errors, 0 unexplained differences, 0 cost overruns, 0 uncovered rules, 0 stale sources |
| Official Round 12 mutation gate, seed 1 | **Fail**. 15/20 killed (75%), 8 by replay and 7 by package tests, 0 unbuilt, 1 must-kill survivor |
| Slice A diagnostic from the official sample | 12/12 killed (100%). Staged Slice B accounted for the other 8 mutants and all 5 survivors. |

Recap scans now read the full rows once. The four-record search originally used 10 Go reads against 7 Python reads. Timezone seeding uses an existence-checked update for an existing owner, which avoids a privacy-memo write when the patch only changes schedule fields. Creating an absent owner writes the owner, the Home policy invalidation, and the privacy memo in the same deletion-fenced transaction.

The official source-mutation result was verified at 2026-12-11 11:45 UTC using `scripts/parity.sh mutate -unit user-content -seed 1`. The Round 12 mutation sampler takes every Go file matched by `go_paths`, including staged Slice B. It classified removal of the fenced profile DELETE write in `internal/adapters/usercontentstore/delete.go:75` as must-kill. Must-kill credit requires HTTP replay. The registered unit has no profile DELETE route, and the green Slice B package tests cannot provide must-kill credit. The other survivors are two staged button decoder mutations and two staged webhook adapter mutations. The Slice A diagnostic classifies the same sample by file ownership at the staging commit. A Captain-owned mutation scope keyed to the registered slice is required to certify Slice A while Slice B is staged.

`go build ./...`, `go vet ./...`, and `make arch` passed. `make lint` reported 0 issues. `lanecheck` against the Round 12 integration commit reported 0 violations. The Firestore and Redis race suite passed for `internal/api/usercontent`, `internal/adapters/usercontentstore`, `cmd/parityd`, and `cmd/apid` with `-p 1 -count=1`. Package serialization keeps the parityd fixture test's `FLUSHDB` from clearing the adapter tests' keys during the run.

See [serving dependencies](requests/content-integrations.md) before directing live requests to Slice A. Both Go mounts use Slice A. The eight staged Slice B routes, 40 draft fixtures, and design rev 2 match staging commit `682b194f5be4aae48637b5f3ce9885b54eae3b42`.
