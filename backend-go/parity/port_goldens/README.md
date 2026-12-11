# port_goldens: the Python side of the Go port's parity harness

Records what the real Python backend does for one parity case, so a Go draft can be measured
against it (`cd backend-go && make parity UNIT=<unit-id>`). Nobody types an expected value:
`then` in every case file under `backend-go/parity/corpus/` comes from here. The loop and the
case format are in [`backend-go/docs/port-lane.md`](../../../backend-go/docs/port-lane.md) and
[`backend-go/parity/README.md`](../../../backend-go/parity/README.md).

```bash
cd backend-go
make parity-record UNIT=<unit-id> [CASE=<case-id>]   # write `then`, `python` and MANIFEST.json
make parity-rerecord UNIT=<unit-id>                  # record again, reversed; bytes must match
cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens \
    variants --unit <unit-id> --seed 1 --count 20 --out /tmp/held-out   # derived cases, kept outside the repo
../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens openapi --unit <unit-id>
```

| File | Holds |
| --- | --- |
| `__main__.py` | `record`, `variants`, `openapi`; one fresh process per case, each on its own emulator project |
| `app.py` | The hermetic app: `testing/e2e/conftest.py`'s environment on the Firestore emulator, the frozen clock, seeded ids, the operation meter, quiesce, and server-timestamp masking |
| `providers.py` | The loopback provider stub: answers only `given.providers` rows, 599 for anything else, and logs every call |
| `snapshot.py` | Canonical JSON, the emulator's REST API (seed, dump, changed documents), the manifest |
| `variants.py` | Held-out variants of recorded cases (boundary, absent field, unicode, reorder, second tenant) and the OpenAPI slice |

What makes a recording repeatable:

- **Clock.** `datetime.datetime.now/utcnow` return `given.clock`. `time.time()` and
  `date.today()` are left real: freezing them breaks the Firestore client's retry deadlines.
  A value written from the store's server timestamp is replaced with `<server-timestamp>`
  when it falls inside the case's own run window.
- **Ids.** `uuid.uuid4` and Firestore's automatic document id draw from a sequence seeded by
  `given.id_seed`; `cmd/parityd` derives the same sequence.
- **Isolation.** One process and one emulator project per case; Redis is the in-memory fake,
  seeded from `given.redis`; no credential variable may be set and every host must be loopback.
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
