# Support admin

Slice 1 inspection behavior and route declarations. See [DESIGN](../../../docs/ports/support-admin/DESIGN.md) and the [staging handoff](../../../docs/ports/support-admin/WIRING.md).

| Rule | Test |
| --- | --- |
| Existing restrictions stay in force through the deadline. Expired stages follow the configured decay path and legacy warnings get a bounded window. | `TestReadTimeFairUseDecay` |
| Operator admission, audit ordering, target refusal, response projections, limit and Slice 1 route inventory | HTTP tests in [supportadminstore](../../adapters/supportadminstore/route_test.go) |

## Selected fair-use routes

The apid unit serves one primary Firestore plane. Read-only selection contains
the case lookup and flagged list. Personal status needs write admission
because it can advance one expired stage. The state and deletion marker
are read in one transaction. Cache invalidation follows a committed
transition. Preserve the existing Python enforcement settings, including
the bucket size and the throttle decay switch.

| Contract | Test |
| --- | --- |
| Admin header, status credentials, explicit response fields, expiry writes and meter state | `TestFairUsePython` |
| Combined server admission and deployment exclusion | `TestSupportUnitsHTTP`, `TestSupportUnitsOff` |

Before selection, verify the dashboard data uses the declared state and
event fields. Python accepts additional dictionary keys. The group indexes
are fair_use_events by case_ref and fair_use_state by stage and updated_at
descending. Grant query access, owner state reads and updates, and access
to the shared enforcement Redis. Supply ADMIN_KEY for the dashboard.
Keep the unit out of deployed selections pending review.

Re-record any of the selected units from backend-go in a fresh directory.
Each archive contains request inputs and the Python recorder manifest.
Set unit to fair-use or device-diagnostics.

```sh
unit=fair-use
cases=$(mktemp -d)
archive=$PWD/cmd/apidreplay/testdata/$unit.tar.gz
tar xzf "$archive" -C "$cases"
(cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit "$unit" --dir "$cases")
(cd "$cases" && tar --mtime=@0 --owner=0 --group=0 -czf "$archive" *.json)
scripts/with-redis.sh scripts/with-firestore.sh go test -v ./cmd/apidreplay -run 'Test(FairUse|DeviceDiagnostics)Python'
```
