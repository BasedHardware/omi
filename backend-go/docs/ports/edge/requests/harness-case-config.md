# Request: per-case configuration, process state and faults on a unit's own ports

To: `wave0-cloud-harness`. From: `gp-12-edge`.

Three things a case for this unit must set that `parity-case/v1` has no field for.

## 1. Configuration

Four values change what a route answers: `OMI_FLAGS_FIRESTORE_PROJECT` (unset: flags are
unconfigured; set: the store is read), `MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD`,
`GOOGLE_MAPS_API_KEY` (unset: every render is a 502) and `METRICS_SECRET` (unset: every request
is a 401). Python reads each with `os.getenv` at call time; Go reads each once at mount.

Asked for: `given.config`, a map of key to value, applied to the Python process environment
before the request and handed to `cmd/parityd/unit_<id>.go` so it can rebuild the unit's
config on `POST /parity/v1/reset`. A value `"<emulator project>"` stands for the run's private
project, so the flag store can be the same emulator.

## 2. Process state

Python keeps the flags snapshot in a module global (`utils/omi_flags.py:191`, `_cache`), so
the second flags case in one recorder process is answered from the first case's store. Go
keeps it in the adapter.

Asked for: the recorder clears registered module state between cases (for this unit:
`utils.omi_flags._cache = utils.omi_flags._SnapshotCache()`), and `POST /parity/v1/reset` lets a unit rebuild its adapters.

## 3. Faults on a unit's own ports

`given.faults` names a port. The two this unit needs are its own:
`edge.flags.store` (the flag database read fails: Python must answer from its snapshot or
`version: null`; Go the same) and `edge.trends.topics` (a topic read fails: departure E5).
On the Python side these are a patched `database.omi_flags.read_version` / the `topics`
stream raising.

Asked for: a way for a unit to register fault points by name on both sides, or a statement
that store outages are out of the oracle's scope and stay in Go tests.

Cases waiting: every file under `backend-go/docs/ports/edge/pending-cases/` whose `given` has
`config` or `faults`.
