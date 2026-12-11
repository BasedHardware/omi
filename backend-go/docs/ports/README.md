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

| Lane | Unit | Seen head | Merged head | Routes mounted | Case files | Accepted departures | Open requests |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gp-00-captain | integration | `f310f4d4638` | (this branch) | 0 | 0 | 0 | none |
| gp-01-apix | apix | `4a0bb9ab930` | `4a0bb9ab930` | 0 | 0 | 0 | none |
| wave0-cloud-harness | pilot | `7518c2d15d2` | `7518c2d15d2` | 0 | 25 | 0 | `parityd-archcheck` `units-json-pilot-row`  |
| gp-10-gateway-policy | gateway-policy | `19668330a1a` | `19668330a1a` | 0 | 0 | 0 | none |
| gp-11-gateway-http | gateway | `002d773fe49` | `002d773fe49` | 0 | 59 | 0 | `apix-gateway-shell` `harness-gateway-target` `policy-plane-bridge`  |
| gp-12-edge | edge | `cc4e641bf2c` | `cc4e641bf2c` | 16 | 50 | 1 | `apix-header-values` `apix-output-reason` `apix-raw-body` `harness-binary-bodies` `harness-case-config` `lint-sha1-rollout-bucket` `parityd-registration` `retired-route-manifest-rate-limits`  |
| gp-13-updates | updates | `d11b371762a` | `d11b371762a` | 0 | 91 | 7 | `apix-output` `flagstore-notice` `parity-harness-inputs` `parityd-registration` `round11-u4-expectations` `round11-wiring-and-evidence`  |
| gp-14-telemetry | telemetry | `ded4f959fb1` | `ded4f959fb1` | 22 | 128 | 13 | `apix-shapes` `omi-flags-port` `parity-acceptance` `parity-recorder-csat-clock` `parityd-registration`  |
| gp-15-authsession | authsession | `e580e2d4613` | `e580e2d4613` | 5 | 64 | 0 | `apix-raw-body` `gitignore-apid` `harness-redis-after` `harness-signed-effects` `httpx-form-post` `identity-bearer` `parity-departures` `parityd-registration` `rate-limit-policy` `referral-claim-port`  |
| gp-16-actionitems | action-items | `e0819560299` | `e0819560299` | 18 | 90 | 0 | `display-name-directory` `docstore-tx-count` `effects-job-family` `hot-client-ceiling` `links-in-transaction` `parityd-registration` `product-telemetry` `share-grant-read` `task-search-index` `tenant-callback-capability`  |
| gp-17-appscatalog | apps-catalog | `67d2c3cd6d0` | `537b794dd47` | 15 | 80 | 0 | `parity-mutation-observability` `parityd-registration` `registration`  |
| gp-18-scheduledjobs | scheduled-jobs | `d2630b82073` | `d2630b82073` | 0 | 0 | 0 | none |
| gp-19-folders | folders | `96b73ca4f20` | `96b73ca4f20` | 9 | 65 | 1 | `apid-registration` `conversation-views` `home-invalidation` `parityd-registration` `plain-error-response`  |
| gp-20-phonecalls | phone-calls | `49d5ae140c9` | `49d5ae140c9` | 6 | 80 | 33 | `apix-signed-body-and-raw-output` `parity-case-fields` `parityd-registration` `registration` `round-11-go-expectations` `signed-form-admission` `token-recording`  |
| gp-21-conversations-read | conversations-read | `3c500d5aeee` | `3c500d5aeee` | 8 | 53 | 2 | `folders-view-wiring` `transcript-search`  |
| gp-22-conversations-write | conversations-write | `e322f78b497` | `e322f78b497` | 0 | 53 | 15 | `conversation-view` `docstore-commit-time` `erasure-runner-cascade-flag` `paid-lock-heal-port` `search-index-convergence` `speaker-learning-dispatch`  |
| gp-23-memories | memories | `230c870d69e` | not merged | 1 | 62 | 0 | `review-source-authority`  |
| gp-24-users | users | `f67ca04c6a5` | `f67ca04c6a5` | 18 | 59 | 0 | `parity-observations` `remaining-owner-contracts` `slice-2-captain` `slice-2-cross-lane`  |
| gp-25-goals | goals | `ca8a0ab64a4` | `ca8a0ab64a4` | 18 | 44 | 0 | none |
| gp-26-workstreams | workstreams | `804a9627775` | `804a9627775` | 14 | 60 | 0 | `composition`  |
| gp-27-entitlements | entitlements | `3d6f0a32dd0` | `3d6f0a32dd0` | 6 | 30 | 0 | `fsr-writer-fence` `p1-mutation-oracle` `plan-catalog`  |
| gp-28-account-lifecycle | account-lifecycle | `9aea81afb81` | `9aea81afb81` | 0 | 0 | 0 | `cutover-fence-evidence` `wipe-covers-go-intents`  |
| gp-29-user-notifications | user-notifications | `6bae1ba168d` | `6bae1ba168d` | 8 | 44 | 0 | none |
| gp-30-user-content | user-content | `9e859771a16` | `9e859771a16` | 15 | 16 | 0 | `content-integrations` `registration` `slice-b-export-admission` `slice-b-registration` `slice-b-share-index` `slice-b-speaker-learning-twins` `slice-b-wipe-coverage`  |
| gp-31-staged-tasks | staged-tasks | `b8913e80b99` | `0672b71eaf0` | 8 | 40 | 0 | `integration`  |
| gp-32-review-entities | review | `e0935d1f7d7` | `b94a839c329` | 2 | 32 | 0 | `integration`  |
| gp-33-auth-fences | auth-fences | `dee92a17075` | `dee92a17075` | 0 | 0 | 0 | `byok-pepper-parity` `docstore-user-root-read` `fence-port` `startup-fence-evidence`  |
| gp-34-developer-api | developer-api | `70cce652a32` | `70cce652a32` | 17 | 29 | 0 | `apix-devapikey` `consumer-ports` `integration`  |
| gp-35-mcp | mcp | `df9a17d05c9` | not merged | 0 | 0 | 0 | none |
| gp-36-integrations | integrations | `12a5057e7a3` | `12a5057e7a3` | 13 | 0 | 0 | `account-erasure` `app-api-reads` `entitlements-port` `import-jobs` `notification-intent` `oauth-egress` `registration` `slice-1a-staging` `token-custody`  |
| gp-37-payments | payments | `9d7bfc656e6` | not merged | 0 | 0 | 0 | none |
| gp-38-tasks-ecosystem | task-integrations | `892bcaa75a7` | `892bcaa75a7` | 8 | 37 | 0 | `action-items-task-sync` `app-idempotency-key` `integration` `slice-1-staging` `staged-tasks-candidate-port` `token-at-rest` `workstreams-read-port`  |
| gp-39-insights | insights | `9e0c9d0c940` | `9e0c9d0c940` | 9 | 13 | 0 | `docstore-graph-reads` `registration`  |
| gp-40-support-admin | support-admin | `67d6cc0e650` | `67d6cc0e650` | 12 | 9 | 0 | `account-deletion-custody` `admin-console-attribution` `apix-operator-principal` `captain`  |
| gp-41-chat-sessions | chat-sessions | `d677d1f63f6` | `d677d1f63f6` | 9 | 9 | 0 | `integration`  |
| gp-42-screen-frames | screen-frames | `a0af2feeb2b` | `a0af2feeb2b` | 17 | 10 | 0 | `integration` `object-store`  |
| gp-43-desktop-proxy | desktop-proxy | `9b138d4f065` | not merged | 0 | 0 | 0 | none |
| gp-44-speech-speakers | speech-speakers | `af45ef2fa07` | not merged | 0 | 0 | 0 | none |
| gp-45-stt-tts-proxy | stt-tts-proxy | `49e2019a74b` | not merged | 0 | 0 | 0 | none |
| gp-46-sweeps | sweeps | `660647d300d` | not merged | 0 | 0 | 0 | none |
