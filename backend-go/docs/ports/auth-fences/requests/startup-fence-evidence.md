# Request: file the G1/G2 off-evidence, the flip order and the preflight

To: `gp-00-captain` and the coordinating thread. From: `gp-33-auth-fences`. Blocks: every route whose accepted class carries a
tenant principal (G1, G2). Supersedes nothing in `account-lifecycle/requests/cutover-fence-evidence.md`. It adds G2 and the cross-service rules.

## Evidence already read (`ro-prod`, 2026-12-11T06:21Z, configuration only, no user data)

- `ACCOUNT_CUTOVER_ENFORCEMENT=off` on `backend-p118351b-61730`, `backend-sync-p280743c-mux1`,
  `backend-integration-4d43231-48518859940-1`, `backend-projection-pump-69ba4fa-45432239458-1` and
  `backend-sync-backfill-p280743c-mux1`. Unset (default `off`, `config/account_cutover.py:16-17`) on
  `desktop-backend-118351bb3795-48663902266-1`.
- No `DIRECTORY_*`, plane or cell variable on `backend-p118351b-61730`.

## Ask

1. Read `DIRECTORY_ROUTING_MODE` on the five other services above with the same tier, and file all of it as the values-file evidence.
   Off means unset or exactly `off` (`config/directory_routing.py:16-18`).
2. Put the flip order in the cutover and directory runbooks (`docs/runbooks/account-cohort-cutover.md`). To enable: ramp Go
   tenant-principal routes to 0; deploy `apid` with the flag on; read the serving revision's `apid_fence_refused_routes`; then
   deploy Python with the flag on. To disable, reverse the order.
3. Add a release preflight. A Go tenant-principal route may serve only while the **serving** revision (each revision in
   `status.traffic` with a positive percent) of `apid` and of every Python user-serving service renders both keys off.
4. Update `README.head.md` "Before any user route serves". G1 and G2: evidence-off plus `apid` startup refusal
   (`auth-fences/DESIGN.md` §3). G3: ported by `gp-33` (`backend/utils/other/endpoints.py:401` at `a09850cd62d`; the cited `:398` has
   drifted).
