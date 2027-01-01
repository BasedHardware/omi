# Task integrations oracle

Round 12 integration base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`.
Measured on m1-mac-studio on 2026-12-11 UTC.
The local replay used the Firestore emulator and Redis, Python source pin
`d757bc0be5b0`, and harness digest `58981b0b233a`.

| Run | Parity | Errors | Unexplained diffs | Cost overruns | Comparator self-test | Official Go mutants killed | Must-kill survivors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Round 12 baseline | 37/37 (1.00) | 0 | 0 | 0 | 171/171 (100%) | 9/20 (45%) | 1 |
| Round 12 expanded corpus | 42/42 (1.00) | 0 | 0 | 0 | 194/194 (100%) | 16/20 (80%) | 0 |

The baseline survivor deleted the fenced update to
`task_feedback.proposed_completion_candidate_id`. The recovery case seeds a
committed feedback receipt and completion Candidate with the link still missing.
The parity mount reads the seeded Candidate through the staged-task store. The
Python recording requires the feedback document to gain the link and kills the
deleted write on replay. A second case verifies outcome attribution through a
Candidate's linked workstream.

Seed 1 produced 20 runnable mutants. Parity replay killed 14. The adapter
package test `TestFeedbackSendsOneCandidateRejection` killed two by catching
the duplicated and deleted Candidate rejection calls. The separate token
self-test detected 8/8 changes in both runs. Slice 2 remains gated and unmounted.

These results belong to the source branch `lane/cloud-w5-gp38-tasks-ecosystem` at `27ed0af5fb81`. This port preserves the 42 cases and their manifest. The following commands require the source branch’s parity harness and run from `backend-go` there.

```sh
make parity UNIT=task-integrations
make parity-selftest UNIT=task-integrations
make parity-mutate UNIT=task-integrations SEED=1
```
