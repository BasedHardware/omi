# pushd custody C0: engine-tagged producer proof and exact-image admission

Record seal repair can now tell a Go pushd producer token from a Python pusher token. A pushd token is released by pod
absence only through a fresh dual-label pod LIST built by the repair's own reader; legacy, file, stale, partial and
hand-built proofs hold it, and an unknown engine is never dead. Prod batch-pipeline-worker deploys gain build
provenance and an admission step that, once the floor exists, runs a release/hold probe inside every digest the Helm,
repair-pin and preserve-live paths would move.

Everything ships dark: the coverage key stays `pusher` (today's exact query), the floor file is absent and
`PRODUCER_PROOF_FLOOR_REQUIRED` is `"0"`, and pushd refuses live custody until the key names pushd. Contract and
activation order: [producer engines and proof coverage](../record-admission.md). Design: SCA-8598 custody rev 5;
implementation SCA-8610.

SCA-8631: the production provenance job now runs the deploy job's full input validation, from one shared
`.github/scripts/validate_deploy_inputs.sh` checked out at the workflow SHA, before its first registry write. A
dispatch the deploy job rejects (for example a preserve-live rollback with a baseline and a rollback receipt but no
explicit prior digest) therefore never pushes or attests an image. `backend/tests/unit/test_deploy_input_validation.py`
pins both the rejected dispatch and the validator-before-push ordering.
