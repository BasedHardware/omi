# Request: the G1/G2 startup refusal, its off-evidence, the flip order and the preflight

To: `gp-00-captain` and the coordinating thread. From: `gp-33-auth-fences`. Blocks: every route whose accepted class carries a
tenant principal (G1, G2). Supersedes nothing in `account-lifecycle/requests/cutover-fence-evidence.md` or the captain's answer
`integration/answers/account-lifecycle-cutover-fence-evidence.md`. It extends that answer to G2 and adds the cross-service rules.

## Evidence already read (`ro-prod`, configuration only, no user data)

- 2026-12-11T06:21Z: `ACCOUNT_CUTOVER_ENFORCEMENT=off` on `backend-p118351b-61730`, `backend-sync-p280743c-mux1`,
  `backend-integration-4d43231-48518859940-1`, `backend-projection-pump-69ba4fa-45432239458-1` and
  `backend-sync-backfill-p280743c-mux1`. Unset (default `off`, `config/account_cutover.py:16-17`) on
  `desktop-backend-118351bb3795-48663902266-1`.
- 2026-12-11T07:10Z: `DIRECTORY_ROUTING_MODE` **unset** (default `off`, `config/directory_routing.py:9-22`) on the serving revisions of
  all six Cloud Run services: `backend`, `backend-sync`, `backend-integration`, `desktop-backend`, `backend-projection-pump`,
  `backend-sync-backfill`.

## Ask

0. **Code, in `cmd/apid` (captain).** Keep `refuseUnfencedCutover` (`cmd/apid/builder.go:142-156`) as the only G1/G2 startup
   mechanism, and extend it:
   - Tighten `config.go:76` to fail closed: `cutoverEnforced` is false only for unset or a trimmed, lowercased value in
     {`""`, `off`, `0`, `false`, `no`}. Today it is true only for {`1`,`true`,`on`,`yes`}, so `enabled` reads as off.
   - Read `DIRECTORY_ROUTING_MODE` in `readRaw` through the same `env` (`builder.Env`), untrimmed. `directoryRouting` is false only
     when it is unset or exactly `off`.
   - Call the refusal when either is on (`main.go:152`), with the key name in the error.
   - Read `BYOK_FINGERPRINT_PEPPER` untrimmed in `readRaw` into `cfg.byokPepper` (for G3; `fence-port.md`).
   - Tests: `auth-fences/DESIGN.md` §8 s1–s4.

   All three keys are then listed by `apid -print-env` under `apid`, and print mode still never evaluates them.
1. **GKE (N5).** Establish whether any GKE Python workload serves tenant HTTP or WebSocket through `get_current_user_uid` or the WS
   auth lanes (candidates by chart: `backend-listen`, `pusher`). For each one that does, read both keys on its ready pods with the same
   tier, and file it with the Cloud Run evidence above as the values-file evidence.
2. Put the flip order in the cutover and directory runbooks (`docs/runbooks/account-cohort-cutover.md`). To enable: ramp Go
   tenant-principal routes to 0. Deploy `apid` with the switch on: the `apid` revision with the flag on never becomes Ready; confirm
   this, with Go tenant routes already ramped to 0. Then deploy Python with the switch on. To disable: Python off first, then `apid`
   off, and confirm that revision is Ready before any Go route ramps up.
3. Add a release preflight. A Go tenant-principal route may serve only while the **serving** revision (each revision in
   `status.traffic` with a positive percent) of `apid`, and of every Python workload from ask 1 and the six Cloud Run services, renders
   both keys off.
4. Update `README.head.md` "Before any user route serves". G1 and G2: evidence-off plus the `apid` startup refusal
   (`auth-fences/DESIGN.md` §3). G3: ported by `gp-33` (`backend/utils/other/endpoints.py:401` at `a09850cd62d`; the cited `:398` has
   drifted).
