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
route with a tenant principal takes traffic.

| Gate | Python | State |
| --- | --- | --- |
| G1 account cutover | `backend/utils/other/endpoints.py:246-261` | apid refuses tenant-capable routes at startup when enforcement is on. [Production evidence pending](integration/answers/account-lifecycle-cutover-fence-evidence.md). |
| G2 directory plane resolution | `backend/utils/other/endpoints.py:57-68` | apid refuses startup unless `DIRECTORY_ROUTING_MODE` is unset or `off`; production state unread |
| G3 BYOK enrolment validation | `backend/utils/other/endpoints.py:401` | not ported; production state unread |

## Routes that wait on something nobody has ported

A route here is built and tested but answers differently from Python in a state production can
be in. It takes no traffic until the named piece exists.

| Route | Waits on | Until then |
| --- | --- | --- |
| `GET /v2/desktop/update-policy` | a reader of the flag store rule `maintenance_notice` ([answer](integration/answers/updates-flagstore-notice.md)) | serves the policy with no notice overlay, which equals Python only while the rule is off |
| `GET /v1/announcements/pending`, `POST /v1/announcements/{announcement_id}/dismiss` | the same reader ([answer](integration/answers/telemetry-omi-flags-port.md)) | treat the rule as off for everyone |

## Round 9 parity

| Unit | Passed | Score | Replay scope |
| --- | ---: | ---: | --- |
| Action items | 70/85 | 0.82 | Full corpus |
| Apps catalog | 40/40 | 1.00 | Recorded subset. 39 cases await fixture migration and recording. |
| Conversations read | 49/51 | 0.96 | Full corpus |
| Conversations write | 19/52 | 0.37 | Full corpus |
| Edge | 36/36 | 1.00 | Full corpus. Mutation replay killed 3/20, below its 80% threshold. |
| Folders | 55/65 | 0.85 | Full corpus |
| Goals | — | — | 25 cases await recording |
| Memories | 62/62 | 1.00 | Full corpus |
| Phone calls | 20/33 | 0.61 | Earlier lane replay of the recorded subset. 47 cases remain pending. |
| Pilot | 25/25 | 1.00 | Full corpus |
| Telemetry | 88/125 | 0.70 | Full corpus |
| Updates | 60/76 | 0.79 | Full corpus |
| User notifications | — | — | 19 cases await recording |
| Users | 59/59 | 1.00 | Full corpus |

See the [Round 9 record](integration/rounds/2026-12-11-round-9.md) for replay evidence and rulings.

## Round 10 draft registration

parityd now registers 19 API fixtures, including workstreams, entitlements,
user-content, staged-tasks and review. Their apid routes are draft mounts.
The new fixture inputs need oracle recording or refreshed evidence before
they can support a traffic decision.

## Round 11 integration

The folders factory uses the conversation views adapter. Workstream PATCH stays
outside the parity registry pending the association-index refresh. See the
[Round 11 record](integration/rounds/2026-12-11-round-11.md) for the merged heads
and replay counts.

## Units

"Seen head" is the lane branch's head at the last round. "Merged head" is the newest lane commit
contained in the integration branch. "Case files" excludes the manifest and OpenAPI metadata;
"accepted departures" counts those whose `expect_go` the captain has set. "Open requests" lists a
unit's request files with no answer, or with an answer that says `Status: open`.
