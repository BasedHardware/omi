# Batch replay comparator CLI

Run from the Go module with streams containing one batch-decision/v1 JSON
record per line. The commit flag pins the Go emitter's full implementation SHA.

```sh
go run ./cmd/batchcompare -python /tmp/python.jsonl -go /tmp/go.jsonl \
  -output /tmp/batch-report.json -commit "$go_sha" -what-if
```

| Behavior | Exit or test |
| --- | --- |
| Comparable streams with no open differences | Exit 0 |
| Open comparison findings | Exit 1 |
| Bad flags, malformed input, policy or commit mismatch, or output failure | Exit 2 |
| Value-free JSON and mode 0600 | `TestExitCodesAndValueFreeReport` |
| Existing output stays intact | `TestRefusesExistingReport` |
| Git worktree outputs are refused, including through symlinked directories | `TestRefusesGitWorktreeThroughSymlink` |

Use `-what-if` for proposed-rule counts. Proposals leave the gate count
unchanged. The JSON report never includes decision values, case names, join
keys, or transcript material.

Pass `-final` with two quiet JSON snapshots to compare final text, speech
milliseconds, paid counts by route and conversation membership. The default
invocation continues to compare decision streams. Final snapshots identify
conversations by their capture membership. Reports include the approved
`GB-SPLIT` count for regroupings at real capture gaps whose ordered text,
speech and paid totals agree and whose upload metrics pass.

Pass `-final -require-firestore-budget` for qualification. Both snapshots
must include complete Firestore read and write counters on the same inputs.
Each count may be at most 5% above the Python reference.
