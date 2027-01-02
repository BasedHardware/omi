# port_goldens: the Python side of the Go port's parity harness

Records what the real Python backend does for one parity case, so a Go port can be measured
against it by a Go test that replays the case. Nobody types an expected value: `then` in every
`parity-case/v1` file comes from here.

Restored from integration commit `4eea163ae9` (the `make parity-*` wrapper and `cmd/parityd` are
not on `main`). Run it directly; it needs a loopback Firestore emulator and nothing else:

```bash
cd backend
../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens \
    record --unit <unit-id> [--case <case-id>] [--dir <case directory>]   # write `then`, `python`, MANIFEST.json
... record --unit <unit-id> --dir <dir> --check   # record again, reversed, into a temp dir; bytes must match
```

`--dir` keeps a unit's cases beside the Go test that replays them, for example
`../backend-go/cmd/apidreplay/testdata/users` (the W1 write wave, replayed by
`go test ./cmd/apidreplay` on the emulator and Redis); without it the directory is
`backend-go/parity/corpus/<unit-id>/`. `<unit-id>` must be in `backend-go/parity/port_goldens/units.json`, the recorder's registry (archcheck reads `parity/units.json` as its design-note map, so the recorder's copy lives here).

| File | Holds |
| --- | --- |
| `__main__.py` | `record`, `variants`, `openapi`; one fresh process per case, each on its own emulator project |
| `app.py` | The hermetic app: `testing/e2e/conftest.py`'s environment on the Firestore emulator, the frozen clock, seeded ids, the operation meter, quiesce, and server-timestamp masking |
| `providers.py` | The loopback provider stub: answers only `given.providers` rows, 599 for anything else, and logs every call |
| `snapshot.py` | Canonical JSON, the emulator's REST API (seed, dump, changed documents), the manifest |
| `app.py` emitters | One function per extra `then` field, registered with `@emitter('<field>')` (see below) |
| `variants.py` | Held-out variants of recorded cases (boundary, absent field, unicode, reorder, second tenant) and the OpenAPI slice |

What makes a recording repeatable:

- **Clock.** `datetime.datetime.now/utcnow` return `given.clock`. `time.time()` and
  `date.today()` are left real: freezing them breaks the Firestore client's retry deadlines.
  A value written from the store's server timestamp is replaced with `<server-timestamp>`
  when it falls inside the case's own run window.
- **Ids.** `uuid.uuid4` and Firestore's automatic document id draw from a sequence seeded by
  `given.id_seed`; `cmd/parityd` derives the same sequence.
- **Isolation.** One process and one emulator project per case; Redis is the in-memory fake,
  seeded from `given.redis` (and `given.redis_sets`); no credential variable may be set and every
  host must be loopback. The bounded client deadline-bound requests use
  (`redis_db.request_deadline_redis_client`) is relinked to the same fake, so its writes are seen.
- **Cost.** Reads are documents looked up (found or not), query results, one per empty query
  and skipped offset rows; writes and deletes are committed writes.

Every value in a case is invented (`uid-test-…`). The synthetic principal is
`Authorization: Bearer apitest-admin-key-0123456789abcdef<uid>`, the admin-key form
`utils/other/endpoints.py` accepts and the Go shell's test key.
The updates fixtures use these synthetic values for route-specific keys.

| Variable | Fixture value |
| --- | --- |
| `DESKTOP_PREVIEW_PUBLISH_KEY` | `apitest-preview-publish-key-0123456789abcdef` |
| `BETA_PROMOTION_TOKEN` | `apitest-beta-promotion-token-0123456789abcdef` |

The recorder sends HTTPX requests to `api.github.com` to the loopback stub. Use
`github.releases` as the lane and `match.query` for page-specific responses. Put
specific rows before fallback rows. Both runtimes seed Redis from `given.redis`
string values. List string keys to read after quiesce in `given.redis_observe`.
The recorder writes their values to `then.redis_after`, using null for an absent key.

## Redis effects

`then.redis_changed` lists every key the request wrote or deleted, read after quiesce while the
frozen clock still holds (fakeredis stamps expiries on it): `{"type", "value", "ttl"}` per key,
`null` for a deleted key, the field left out when nothing changed. Strings are text, sets sorted
lists, hashes objects. A TTL that only ran down is not a write; a reset one is. A key naming the
run's emulator project carries `<project>`. A `time.time_ns()` value inside a string is masked
like any other real-clock value and needs `server-timestamp-in-window` in the case's `normalize`.

## Adding an emitter

An emitter is one function plus one registration in `app.py`; `run_case` needs no change:

```python
@emitter('taps')                       # the `then` field it fills
def _taps(run: Run):                   # run.case, run.project, run.app, run.fake_redis, run.emulator
    calls = []                         # install wrappers here: after `given` is seeded, before the request
    def finish():                      # after quiesce, inside the frozen clock
        return calls or None           # None leaves the field out, so older cases keep their bytes
    return finish
```

State a case can set up today: `given.firestore` (REST `Value` encoding, `Emulator.seed`),
`given.redis` / `given.redis_sets` / `given.objects` (`_seed_side_stores`), `given.providers`
(the loopback stub), `given.clock` (`freeze_clock`, `_request_clock`), `given.id_seed`
(`seed_ids`), `given.redis_down` (`_redis_outage`), `given.env` (string variables applied last in
`_hermetic_app`, before the app is imported; an empty string unsets the variable).

## Replay checks and limits

Only Python supplies the outcome. A non-null `expect_go` is an error, including
in archived recordings. From `backend-go`, run
`go test -v ./cmd/apidreplay -run 'TestOracleCoverage|TestActionDeleteSiblings'`.
The coverage test matches successful HTTP cases in the replay testdata against
the route dump pinned by `cmd/apid`. It reports units without any such case
and fails on new gaps. A mutation only counts with a Firestore delta. This is a
lower bound on fixture coverage. Separate wire suites, unmounted corpus cases
and known divergences do not count. It does not certify every route in a unit.

Run `scripts/with-firestore.sh scripts/with-redis.sh go test ./cmd/apidreplay`
for real commits. `TestStoreWriteFaults` drops and repeats a set and a delete
independently. Replay compares final documents even where older ports have
different commit counts (reported as `COMMIT-PARITY GAP` with `-v`). Those
ports lack repeated-write parity. Cold desktop usage throttling also differs.
Python records activity before a 429 and Go refuses first. The cold case stays
in `testdata/divergences` outside the parity score. The warm case exercises
the same rate limit with activity already throttled.

The unmounted `action-delete` regression records the removal of the middle
of three items. Regenerate it with the commands above using
`--unit action-delete`. The surviving standalone documents have no delta.
Both descriptions must also remain in the conversation, in order.
