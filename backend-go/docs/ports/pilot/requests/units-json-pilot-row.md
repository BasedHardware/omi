# Request to the captain: fill the pilot's row in `parity/units.json`

From: `wave0-cloud-harness`. Path: `backend-go/parity/units.json` (captain's).

The pilot's row has empty `routes` and `rules`, so the runner reports `rules_uncovered=0`
for it without checking anything. The recorded corpus supports this:

```json
"routes": [{"method": "GET", "path": "/v3/memories"}, {"method": "POST", "path": "/v3/memories"}],
"rules": ["pilot.auth.client-device-registered", "pilot.auth.deletion-fence", "pilot.auth.malformed", "pilot.auth.missing", "pilot.auth.platform-recorded", "pilot.auth.registration-throttled", "pilot.create.validation", "pilot.list.capability-headers", "pilot.list.cursor-validation", "pilot.list.device-scope-validation", "pilot.list.empty", "pilot.list.historical-row-shape", "pilot.list.limit", "pilot.list.newest-first", "pilot.list.offset", "pilot.list.tenant-isolation"]
```

These are exactly the rule ids the 24 cases in `parity/corpus/pilot` name. With them in the
row, deleting a case that is the only one naming a rule turns `rules_uncovered` to 1.

The auth chain the cases exercise also lives in `backend/utils/other/endpoints.py` and
`backend/utils/client_device.py`. Adding them to `python_sources` would make `stale=1` fire
when the gate or the registration changes; after that edit `make parity-record UNIT=pilot`
must run once so the manifest carries the new digests.
