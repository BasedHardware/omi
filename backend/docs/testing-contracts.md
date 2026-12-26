# Backend testing contracts

Moved from `backend/AGENTS.md` (Testing), which keeps the rules that always apply.

## Selector, shards and CI

**Tests are selector-driven.** `scripts/run-unit-ci.sh` is the full GitHub Actions contract: it selects changed-file tests on PRs, runs preflight and type-checking, then invokes `test.sh`; main CI uses it with `--all`. Local pre-push caps runs at 40 files, affected contracts first, and reports deferred coverage. Do not make the hook call the CI runner: bounded push latency protects the normal development loop. The `Backend Unit Tests` workflow fans the same selection out to eight shard jobs (weighted LPT slices, union = the full selection), each under a 1200 s wall budget; every file keeps its own pytest process because sharing sessions is blocked by `sys.modules` contamination. Tests that need live services (Redis, Firebase, real API keys) go in `tests/integration/`, which is not part of selector auto-discovery; note in the PR how you ran them.

The changed-file backend unit selector runs the Firestore guard set for every serving-query inventory Python source change, including router/helper changes, and for manifest, registry, and guard-support changes. The readiness-gate workflow callsites are listed and discoverable in the linked Firestore guide.

All selector modes require exact `testing/workflow_contracts.json` mappings to discovered tests; wildcards do not count. Use `--check-deployment-contracts`.

**Runtime image contracts.** `runtime_images.json` owns image, Dockerfile, context, entrypoint and deploy-workflow registration. `make runtime-image-source-closure` gates source closure and workflow Dockerfile smoke coverage locally and in CI. `make runtime-image-smoke SERVICE=pusher` builds one image, checks every reachable third-party module is installed offline, then imports the registered isolated entrypoint. PR CI builds every registry-selected CPU image; deployment workflows build, smoke, then publish. GPU builds use the same dependency probe but defer full import until model initialization is lazy. Do not add a hand-maintained image-layout test or workflow mapping; add the service to the registry instead.

**OpenAPI contract runner** — OpenAPI contract checks use `backend/scripts/openapi_runner.sh`, which syncs the pinned `backend/openapi-requirements.txt` runner env and prewarms `tiktoken`; CI and `scripts/pre-push` must use this same path.

**Released app-client compatibility** — `scripts/check_app_client_openapi_compatibility.py` compares the exported app-client schema directionally: old requests stay accepted, new responses stay decodable. Optional request fields and additive response fields are allowed. Retain deprecated boundaries or version endpoints; never allowlist breaks. [C10](../../scripts/dev-harness/CLIENT_COMPAT.md) defines actual released-consumer fixtures; capture/replay remains pending.

## Isolation and fakes

Run `python scripts/check_test_fidelity_diff.py --base origin/main` from `backend/` to check added lines for Python source reads and new test files for more than 15 patches. Passing test paths instead checks each whole file as new. For a linter or other test whose subject is source code, explain the exception in a file comment such as `# test-fidelity: allow verifies the import checker against Python source`.

**Test isolation / import purity** — never mutate `sys.modules` at module scope in tests; production modules must not construct clients or do IO at import time. Sanctioned seams: `monkeypatch.setattr` on a lazy-held singleton, FastAPI `app.dependency_overrides`. Enforced by `python scripts/check_module_stub_pollution.py` and `python scripts/scan_import_time_side_effects.py`. Full prescription: `backend/docs/test_isolation.md`.

**Firestore transaction fakes** — a fake at this service boundary must enforce its ordering and constraint semantics. Use `tests.unit.fixtures.strict_firestore_transaction.StrictFirestore` for transaction tests that need document-reference reads plus `set`/`update`: it rejects reads after the first write, the production rule that #9739's lenient fake missed. If an incident requires queries, deletes, retry, or contention behavior, first cover it with the Firestore emulator; extend the fixture only for a proven hermetic guard.

Pre-mock heavy deps before importing the module under test. Use `patch.object(target_module, "func")` not string-based `patch("module.func")` — the string form silently patches the wrong reference if the function was already imported. When modules construct objects at import time, use lazy getters to avoid triggering heavy init in tests.

## Memory continuity gauntlet gates

Do not confuse these gates — a green live gauntlet does **not** prove hermetic
pipeline invariants, and hermetic tests do **not** prove deployed-backend continuity.
Gate-by-gate coverage matrix: `backend/docs/memory-continuity-gates.md`.
CI runs `python3 backend/scripts/memory-continuity-gauntlet.py --self-check` only.
Live suites record `NOT_RUN` when credentials/backend are unavailable — never fake `GO`.
