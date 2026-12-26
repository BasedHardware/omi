# Desktop

Slice 1a serves the seven public desktop routes from the
[desktop design](../../../docs/ports/desktop/DESIGN.md).
The unit has a single Redis PING port and includes no tenant storage.

| Rule | Test |
| --- | --- |
| Health provenance, readiness statuses, domain-association bytes and permanent VM tombstones match the draft vectors | `TestDraftParityFixtures` |
| The root is exact and the public routes bypass tenant admission | `TestRootDoesNotCatchOtherPaths`, `TestPublicPolicyAssertion`, `TestPublicRoutesWithRedisAndFirestoreFences` |
| Presence of a company LLM credential refuses startup | `TestCredentialPresenceRefusesStartup` |
| An unknown probe result fails closed | `TestUnknownReadinessObservationFailsClosed` |

TestDesktopPublicPython replays check_desktop.py's FastAPI responses from
internal/api/updates/rules/testdata. Redis is live, unreachable or unconfigured
(the nil probe is a unit-only case because apid requires Redis). The health
routes retain the D-5 runtime identity difference. Every other field, including
empty and missing provenance, is compared without normalization.

## Desktop migration checks

Registering the units leaves both production lists unchanged. Use separate
processes for public desktop probes and provider-backed routes. Run the
commands below from backend-go with the repository Go toolchain and local
emulators. Each package README contains the Python recording commands.

```sh
pkgs='./cmd/apid ./cmd/apidreplay ./internal/adapters/chatextrasstore ./internal/adapters/githubreleases ./internal/adapters/integrationsstore ./internal/adapters/integrationstailstore ./internal/adapters/screenframestore ./internal/adapters/updatesstore ./internal/adapters/voiceproxystore ./internal/api/chatextras ./internal/api/integrationstail ./internal/api/screenframes ./internal/api/transcribehttp ./internal/api/updates/... ./internal/api/voiceproxy ./internal/api/integrations ./internal/api/desktop/... ./internal/adapters/desktopstore'
git diff --name-only --diff-filter=AM origin/main | grep '\.go$' | sed 's,^backend-go/,,' | xargs gofmt -w
go build ./...
go vet ./...
go run ./tools/archcheck .
golangci-lint run $pkgs
make apiddiff
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test ./cmd/apid -count=1
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 $pkgs
./scripts/parity/run.sh --cohort 1
./scripts/parity/run.sh --cohort 3
```

### Limits to check before routing

Paths in the Python column start at backend. Go paths start at backend-go/internal.
The references describe the supported scope of the comparisons.

| Area | Python | Go | Behavior |
| --- | --- | --- | --- |
| Provenance | routers/desktop_core.py:24 | api/desktop/core.go:15 | Root and health report the serving runtime. |
| Release queries | routers/desktop_tts_updates.py:140 | adapters/voiceproxystore/releases.go:26 | Pages of 500, including a final empty read at exact multiples. |
| Release cache | utils/github_releases.py:34,141 | adapters/updatesstore/releases.go:126,239 | Go shares tag hits and misses through Redis and records a separate last-good timestamp. |
| Publisher | routers/updates.py:1232,1315 | api/updates/control.go:61, api/updates/stable.go:24 | 1 MiB request ceiling. Admin authentication precedes model validation when both fail. |
| Candidate evidence | utils/beta_candidate_evidence.py:157,168,186 | adapters/githubreleases/candidate.go:38,76,95 | 15 s total per call, 8 MiB per JSON document and 40 lowercase hex digits for commit IDs. |
| Realtime | routers/desktop_realtime.py:138,177,311 | api/chatextras/realtime.go:15,176, adapters/chatextrasstore/realtime.go:78 | 15 s total, 1 MiB request and provider response limits. Counters must fit int64. |
| Direct chat | utils/llm/clients.py:290, routers/desktop_chat.py:1282,1824 | adapters/chatextrasstore/messages.go:36,92,124, api/chatextras/direct_stream.go:188, api/chatextras/managed.go:70 | Keep BYOK on Python. One retry with a fixed default delay, 120 s total and 16 MiB replies or events. Usage writes share request cancellation. |
| Chat accounting | database/llm_usage.py:301 | adapters/chatextrasstore/managed.go:62,91, adapters/chatextrasstore/store.go:204 | Fenced read-modify-write adds a daily document read per update compared with a field transform. |
| Gemini | routers/desktop_proxy.py:114,414, utils/llm/vertex_reservation_state.py:379 | api/chatextras/gemini.go:148,213, adapters/chatextrasstore/gemini_reservation.go:71 | Managed pins only. Each reservation check reads Redis. Streams have a 75 s total deadline in Go and an idle deadline in Python. |
| Speech | routers/desktop_tts_updates.py:180,229, utils/tts.py:424, routers/tts.py:78 | api/voiceproxy/speech.go:32,86, api/voiceproxy/unit.go:50, adapters/voiceproxystore/speech.go:111,145 | Keep BYOK on Python. 1 MiB synthesis and preference writes, 30 s legacy and 60 s Gemini total, 32 MiB legacy audio and 16 MiB Gemini events. |
| Owner frames | routers/screen_frames.py:81,366, database/screen_frames.py:93 | adapters/screenframestore/screenshots.go:20,79, adapters/screenframestore/approved.go:73 | Up to 200 rows. Cleanup reads at most five receipts inline with a three-second deadline. Python submits cleanup to the storage executor. |

X reads need single-field indexes for kind and descending created_at. A kind
filter reads all matches before limiting in both runtimes. The X authorization
URL uses X_OAUTH_CLIENT_ID, X_OAUTH_CLIENT_SECRET, X_OAUTH_REDIRECT_URI and
optional X_OAUTH_SCOPES. Use the same Redis as the Python callback. X sync
requires the extraction and memory indexing path in utils/x_connector.py:356,472.
The callback at routers/x_connector.py:119 starts that path after connection.
Keep both together on Python. The screen-frame adjudication writer and late
notes refresh remain together on Python at routers/screen_frames.py:202.
