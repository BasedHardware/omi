# Request: settle G1 (account cutover fence) by evidence or by port

To: `gp-00-captain`. From: `gp-28-account-lifecycle`. Blocks: every `apid` route whose auth class carries a
tenant principal: every class except `AuthNone`, `AuthInternalOIDC` and `AuthAdminKey`
(`backend-go/internal/platform/apix/admit.go:54`; `docs/ports/README.md` "Before any user route serves", G1).

## Decision (rev 3)

The Pipeline goal owner selected **option 1, evidence-off** (`SCA-8321`, comment `01a263c4-bb66-76d5-9477-7e19ad9917e6`,
2026-12-11T06:22Z): fail-closed `apid` startup refusal for every tenant-principal auth class when `ACCOUNT_CUTOVER_ENFORCEMENT` is
not off. The posted config snapshot (item (i)) supports the flag-off premise. Still open:

- **Item (ii), the one budgeted non-legacy cutover-state aggregation**, completes the evidence packet. It is authorized separately:
  the read budget (one aggregation query) is stated on the tracking issue before the run, and the readback posts the count, the UTC
  read time and the GCP tier used. This lane has no production access and does not run it.
- **DESIGN §7 case 19 stays the serving gate** for every tenant-principal auth class: no route of such a class serves from `apid`
  until the startup-refusal test passes for each class.

Option 2 is not selected. It stays below as the specification if G1 is reopened.

## What

Python runs `enforce_account_cutover_http_access` inside every `get_current_user_uid*`, after the deletion gate
(`backend/utils/other/endpoints.py:246-261,361-362`), and the dev API key, MCP key and MCP OAuth dependencies run it too
(`backend/dependencies.py:50-62,85,120,166,302`; `backend/utils/mcp_server/auth.py:55-78,107,176,192`). Go's twins are
`AuthDevAPIKey`, `AuthMCPKey` and `AuthMCPOAuth`. It is a no-op unless `ACCOUNT_CUTOVER_ENFORCEMENT` is on
(`backend/config/account_cutover.py:16-17`, default `off`). The empty `ACCOUNT_CUTOVER_COHORT` does **not** make the fence moot:
`AccountCutoverCoordinator.begin` defaults to `data_plane='cell'`, which skips the cohort check
(`backend/utils/account_cutover/coordinator.py:195-202`), so operator-run cell cutovers can create `migrating`/`migrated` records.

## Ask (option 1 selected; option 2 kept for the record)

1. **Evidence-off.** Someone with read access files, on the tracking issue:
   - (i) the rendered `ACCOUNT_CUTOVER_ENFORCEMENT` value for every revision serving Python user, dev API, MCP or MCP OAuth routes;
   - (ii) a collection-group count of `account_cutover/state` documents whose `state != 'legacy'`. Before the run, state the read budget
     on the issue: one aggregation query.

   `apid` then reads the same rendered key at startup and, when it is on, refuses to mount **any route whose auth class carries a
   tenant principal** (every class except `AuthNone`, `AuthInternalOIDC` and `AuthAdminKey`), decided by auth class rather than by a
   route list. That startup check is a small addition in `cmd/apid` plus a test that covers each tenant-principal class
   (DESIGN §7 case 19).
2. **Port.** A lane is briefed to build the adapter behind the `Fence` port (`integration/answers/apix-auth-fences.md`), with the
   behaviour table in `account-lifecycle/DESIGN.md` §2 G1. The rules:
   - Reachability is a closed `Policy` field, not a path prefix.
   - It runs on the same scope as option 1: every route whose auth class carries a tenant principal (dev API key, MCP key and MCP
     OAuth callers included; an MCP caller without a Request is evaluated as a mutating `POST`).
   - The adapter never fences L1–L3 or L6.
   - It does not reuse the Redis idle bit without the epoch/writer CAS protocol (`backend/database/account_cutover.py:19-90`).

## Why it is a request

Neither option is inside this lane. Option 1 needs production reads this lane does not have. Option 2 is an `apix` adapter that the
captain routes.
