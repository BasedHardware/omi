# Integration

- Register `mountGoals` in `cmd/parityd/main.go`. Wire it in the API builder and regenerate `cmd/apid/units_gen.go`.
- Register the 18 Go methods and paths in `parity/units.json`, using the rule IDs in ORACLE.md. Record and replay the corpus before cutover.
- Route the four generated-compute methods to Python ahead of parameterized Go paths. Check the effective migration router with GET `/v1/goals/advice` and GET `/v1/goals/suggest`.
- Add a closed goal data-domain label if the manifest requires one. The draft uses the shared action-items domain for the goal/task workflow.
- Share canonical response projection contracts for linked tasks and workstreams when those units expose them. The draft reads linked rows and projects explicit response fields in the same owner snapshot.
