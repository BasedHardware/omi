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

## Routes that wait on something nobody has ported

A route here is built and tested but answers differently from Python in a state production can
be in. It takes no traffic until the named piece exists.

| Route | Waits on | Until then |
| --- | --- | --- |
| `GET /v2/desktop/update-policy` | a reader of the flag store rule `maintenance_notice` ([answer](integration/answers/updates-flagstore-notice.md)) | serves the policy with no notice overlay, which equals Python only while the rule is off |
| `GET /v1/announcements/pending`, `POST /v1/announcements/{announcement_id}/dismiss` | the same reader ([answer](integration/answers/telemetry-omi-flags-port.md)) | treat the rule as off for everyone |
| every user route of the phone-calls unit | the subscription rules, which no lane ports ([answer](integration/answers/phone-calls-entitlements-port.md)) | answer `500` with reason `plans_unported` and place no call |
| `GET /v1/folders/{folder_id}/conversations`, `PATCH /v1/conversations/{conversation_id}/folder` | the conversations unit ([answer](integration/answers/folders-conversation-views.md)) | answer `500` with reason `views_unported` and write nothing |

## Units

"Seen head" is the lane branch's head at the last round. "Merged head" is the newest lane commit
contained in the integration branch. "Case files" counts `parity/corpus/<unit>/*.json`;
"accepted departures" counts those whose `expect_go` the captain has set. "Open requests" lists a
unit's request files with no answer, or with an answer that says `Status: open`.

| Lane | Unit | Seen head | Merged head | Routes mounted | Case files | Accepted departures | Open requests |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gp-00-captain | integration | `60954c42d39` | (this branch) | 0 | 0 | 0 | none |
| gp-01-apix | apix | `cd72b0ba02c` | `cd72b0ba02c` | 0 | 0 | 0 | none |
| wave0-cloud-harness | pilot | `f11db4864fe` | `f11db4864fe` | 0 | 27 | 0 | `parityd-archcheck` `units-json-pilot-row`  |
| gp-10-gateway-policy | gateway-policy | `19668330a1a` | `19668330a1a` | 0 | 0 | 0 | none |
| gp-11-gateway-http | gateway | `002d773fe49` | `002d773fe49` | 0 | 59 | 0 | `apix-gateway-shell` `harness-gateway-target` `policy-plane-bridge`  |
| gp-12-edge | edge | `704696f56ff` | `704696f56ff` | 16 | 38 | 0 | `apix-header-values` `apix-output-reason` `apix-raw-body` `harness-binary-bodies` `harness-case-config` `lint-sha1-rollout-bucket` `retired-route-manifest-rate-limits`  |
| gp-13-updates | updates | `17121a460cd` | `17121a460cd` | 0 | 76 | 0 | `apix-output` `flagstore-notice` `parity-harness-inputs`  |
| gp-14-telemetry | telemetry | `d5b165ac75e` | `d5b165ac75e` | 22 | 127 | 0 | `apix-shapes` `omi-flags-port`  |
| gp-15-authsession | authsession | `c355992b69b` | `c355992b69b` | 5 | 64 | 0 | `apix-raw-body` `gitignore-apid` `harness-redis-after` `harness-signed-effects` `httpx-form-post` `identity-bearer` `parityd-registration` `rate-limit-policy` `referral-claim-port`  |
| gp-16-actionitems | action-items | `9dc19fc882e` | `9dc19fc882e` | 19 | 85 | 0 | `display-name-directory` `docstore-tx-count` `effects-job-family` `hot-client-ceiling` `links-in-transaction` `product-telemetry` `share-grant-read` `task-search-index` `tenant-callback-capability`  |
| gp-17-appscatalog | apps-catalog | `9cf10bf762d` | `9cf10bf762d` | 15 | 79 | 0 | `parity-harness-inputs` `registration`  |
| gp-18-scheduledjobs | scheduled-jobs | `2837491223a` | `2837491223a` | 0 | 0 | 0 | `docstore-unowned-writes`  |
| gp-19-folders | folders | `373f8ec2d98` | `373f8ec2d98` | 0 | 65 | 0 | `conversation-views`  |
| gp-20-phonecalls | phone-calls | `e97856661ea` | `e97856661ea` | 0 | 80 | 0 | `apix-signed-body-and-raw-output` `entitlements-port` `parity-case-fields` `registration`  |
| gp-21-conversations-read | conversations-read | `527b3385c24` | `527b3385c24` | 0 | 52 | 0 | `folders-view-wiring` `transcript-search`  |
| gp-22-conversations-write | conversations-write | `97217ddb3ee` | `97217ddb3ee` | 0 | 0 | 0 | `conversation-view` `erasure-runner-cascade-flag` `paid-lock-heal-port` `search-index-convergence` `speaker-learning-dispatch`  |
| gp-23-memories | memories | `6fd5bfa26b3` | `6fd5bfa26b3` | 0 | 0 | 0 | `review-source-authority`  |
| gp-24-users | users | `76de7d8b287` | `76de7d8b287` | 0 | 46 | 0 | `parity-observations` `remaining-owner-contracts`  |
