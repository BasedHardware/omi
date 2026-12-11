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
| G2 directory plane resolution | `backend/utils/other/endpoints.py:57-68` | not ported; production state unread |
| G3 BYOK enrolment validation | `backend/utils/other/endpoints.py:398` | not ported; production state unread |

## Routes that wait on something nobody has ported

A route here is built and tested but answers differently from Python in a state production can
be in. It takes no traffic until the named piece exists.

| Route | Waits on | Until then |
| --- | --- | --- |
| `GET /v2/desktop/update-policy` | a reader of the flag store rule `maintenance_notice` ([answer](integration/answers/updates-flagstore-notice.md)) | serves the policy with no notice overlay, which equals Python only while the rule is off |
| `GET /v1/announcements/pending`, `POST /v1/announcements/{announcement_id}/dismiss` | the same reader ([answer](integration/answers/telemetry-omi-flags-port.md)) | treat the rule as off for everyone |
| `GET /v1/folders/{folder_id}/conversations`, `PATCH /v1/conversations/{conversation_id}/folder` | the conversations unit ([answer](integration/answers/folders-conversation-views.md)) | answer `500` with reason `views_unported` and write nothing |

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

## Units

"Seen head" is the lane branch's head at the last round. "Merged head" is the newest lane commit
contained in the integration branch. "Case files" excludes the manifest and OpenAPI metadata;
"accepted departures" counts those whose `expect_go` the captain has set. "Open requests" lists a
unit's request files with no answer, or with an answer that says `Status: open`.

| Lane | Unit | Seen head | Merged head | Routes mounted | Case files | Accepted departures | Open requests |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gp-00-captain | integration | `08132ca50cd` | (this branch) | 0 | 0 | 0 | none |
| gp-01-apix | apix | `d698d1c0f23` | `d698d1c0f23` | 0 | 0 | 0 | none |
| wave0-cloud-harness | pilot | `e5708e58873` | `e5708e58873` | 0 | 25 | 0 | `parityd-archcheck` `units-json-pilot-row`  |
| gp-10-gateway-policy | gateway-policy | `19668330a1a` | `19668330a1a` | 0 | 0 | 0 | none |
| gp-11-gateway-http | gateway | `002d773fe49` | `002d773fe49` | 0 | 59 | 0 | `apix-gateway-shell` `harness-gateway-target` `policy-plane-bridge`  |
| gp-12-edge | edge | `cb81edd6dd5` | `cb81edd6dd5` | 16 | 36 | 1 | `apix-header-values` `apix-output-reason` `apix-raw-body` `harness-binary-bodies` `harness-case-config` `lint-sha1-rollout-bucket` `parityd-registration` `retired-route-manifest-rate-limits`  |
| gp-13-updates | updates | `6de1e0db550` | `6de1e0db550` | 0 | 76 | 5 | `apix-output` `flagstore-notice` `parity-harness-inputs` `parityd-registration`  |
| gp-14-telemetry | telemetry | `fa3d1e4a22e` | `fa3d1e4a22e` | 22 | 125 | 0 | `apix-shapes` `omi-flags-port` `parity-acceptance` `parity-recorder-csat-clock` `parityd-registration`  |
| gp-15-authsession | authsession | `c355992b69b` | `c355992b69b` | 5 | 64 | 0 | `apix-raw-body` `gitignore-apid` `harness-redis-after` `harness-signed-effects` `httpx-form-post` `identity-bearer` `parityd-registration` `rate-limit-policy` `referral-claim-port`  |
| gp-16-actionitems | action-items | `4899a156219` | `4899a156219` | 19 | 85 | 0 | `display-name-directory` `docstore-tx-count` `effects-job-family` `hot-client-ceiling` `links-in-transaction` `parityd-registration` `product-telemetry` `share-grant-read` `task-search-index` `tenant-callback-capability`  |
| gp-17-appscatalog | apps-catalog | `22fd9c1946d` | `22fd9c1946d` | 15 | 79 | 0 | `parityd-registration` `registration`  |
| gp-18-scheduledjobs | scheduled-jobs | `2837491223a` | `2837491223a` | 0 | 0 | 0 | none |
| gp-19-folders | folders | `963d000c920` | `963d000c920` | 0 | 65 | 1 | `apid-registration` `conversation-views` `home-invalidation` `parityd-registration` `plain-error-response`  |
| gp-20-phonecalls | phone-calls | `4a484f940c4` | `4a484f940c4` | 6 | 80 | 0 | `apix-signed-body-and-raw-output` `parity-case-fields` `parityd-registration` `registration`  |
| gp-21-conversations-read | conversations-read | `dbfb3857498` | `dbfb3857498` | 0 | 51 | 0 | `folders-view-wiring` `transcript-search`  |
| gp-22-conversations-write | conversations-write | `886d658138f` | `886d658138f` | 0 | 52 | 0 | `conversation-view` `erasure-runner-cascade-flag` `paid-lock-heal-port` `search-index-convergence` `speaker-learning-dispatch`  |
| gp-23-memories | memories | `d51e3d82e02` | `d51e3d82e02` | 1 | 62 | 0 | `review-source-authority`  |
| gp-24-users | users | `6feed257465` | `6feed257465` | 18 | 59 | 0 | `parity-observations` `remaining-owner-contracts`  |
| gp-25-goals | goals | `21c660a3afd` | `21c660a3afd` | 18 | 25 | 0 | none |
| gp-26-workstreams | workstreams | `4632ed7ac7e` | `4632ed7ac7e` | 15 | 7 | 0 | `composition`  |
| gp-27-entitlements | entitlements | `bbbec199fe3` | `bbbec199fe3` | 6 | 12 | 0 | `fsr-writer-fence` `plan-catalog`  |
| gp-28-account-lifecycle | account-lifecycle | `ee250520f93` | `ee250520f93` | 0 | 0 | 0 | `cutover-fence-evidence` `wipe-covers-go-intents`  |
| gp-29-user-notifications | user-notifications | `87db6c09b52` | `87db6c09b52` | 8 | 19 | 0 | none |
| gp-30-user-content | user-content | `4d40c92ed74` | `4d40c92ed74` | 15 | 16 | 0 | `content-integrations` `registration`  |
| gp-31-staged-tasks | staged-tasks | `320b1e18e53` | `320b1e18e53` | 8 | 4 | 0 | `integration`  |
| gp-32-review-entities | review | `1e29b20b92c` | `1e29b20b92c` | 2 | 2 | 0 | `integration`  |
