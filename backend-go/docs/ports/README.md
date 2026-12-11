# Go port swarm: units on the integration branch

Rewritten by `docs/ports/integration/round.sh finish` at the end of each merge round; edit
`docs/ports/integration/README.head.md` for the text, never this file. The branch is
`go-port/integration`: drafts only, never merged to `main` from here.

- How a round works, the shared-file rules and the builder a mount file receives:
  [integration/DESIGN.md](integration/DESIGN.md).
- What each round merged and refused, and why: `integration/rounds/`.
- Answers to lanes' requests: `integration/answers/`.

## Before any user route serves

Three fences run inside Python's user-auth dependency and are ported by no lane of waves 0
and 1 ([answer](integration/answers/apix-auth-fences.md)). Each is ported behind the shell's
`Fence` port, or shown to be off in production with the values file as evidence, before a
route that accepts `AuthFirebaseUser` takes traffic.

| Gate | Python | State |
| --- | --- | --- |
| G1 account cutover | `backend/utils/other/endpoints.py:246-261` | not ported; production state unread |
| G2 directory plane resolution | `backend/utils/other/endpoints.py:57-68` | not ported; production state unread |
| G3 BYOK enrolment validation | `backend/utils/other/endpoints.py:398` | not ported; production state unread |

## Units

"Seen head" is the lane branch's head at the last round. "Merged head" is the newest lane commit
contained in the integration branch. "Case files" counts `parity/corpus/<unit>/*.json`;
"accepted departures" counts those whose `expect_go` the captain has set. "Open requests" lists a
unit's request files with no answer, or with an answer that says `Status: open`.

| Lane | Unit | Seen head | Merged head | Routes mounted | Case files | Accepted departures | Open requests |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gp-00-captain | integration | `72203ffa5ca` | (this branch) | 0 | 0 | 0 | none |
| gp-01-apix | apix | `3e0676e7e62` | `3e0676e7e62` | 0 | 0 | 0 | none |
| wave0-cloud-harness | pilot | `1b07367e02a` | not merged | 0 | 0 | 0 | none |
| gp-10-gateway-policy | gateway-policy | `812ad06aca8` | `812ad06aca8` | 0 | 0 | 0 | none |
| gp-11-gateway-http | gateway | `de562b0971c` | `de562b0971c` | 0 | 0 | 0 | none |
| gp-12-edge | edge | `2a98f24af11` | `2a98f24af11` | 0 | 0 | 0 | none |
| gp-13-updates | updates | `6deeb3d12c4` | `6deeb3d12c4` | 0 | 0 | 0 | none |
| gp-14-telemetry | telemetry | `167cf120330` | not merged | 0 | 0 | 0 | none |
| gp-15-authsession | authsession | `d624c110fb0` | not merged | 0 | 0 | 0 | none |
| gp-16-actionitems | action-items | `4dd90389eec` | `a6dbf3c7e51` | 0 | 0 | 0 | none |
| gp-17-appscatalog | apps-catalog |  | not merged | 0 | 0 | 0 | none |
| gp-18-scheduledjobs | scheduled-jobs | `a14f77a5650` | `1c10592178c` | 0 | 0 | 0 | none |
| gp-19-folders | folders | `373f8ec2d98` | `373f8ec2d98` | 0 | 65 | 0 | `conversation-views` `docstore-count-children`  |
| gp-20-phonecalls | phone-calls |  | not merged | 0 | 0 | 0 | none |
