# Integration HTTP surface

`TestSlice1aSurface` pins the first-party routes and request limits.
`TestMountReadOnlyRejectsFirstPartyActivity` checks the first-party
reads with activity hooks.
See the [design](../../../docs/ports/integrations/DESIGN.md) for Python auth effects.

## X reads

Replay checks connection defaults, malformed counts, deletion, owner
isolation, tied or absent dates, kind filters and limit validation. Python
returns whole post documents, including nested provider fields.

```sh
cd ../backend; ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --jobs 3 --unit x-reads --dir ../backend-go/internal/api/integrations/testdata/x-reads
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test ./cmd/apidreplay -run TestXReads
```

TestMessagingLinks and TestMessagingSettings in cmd/apidreplay compare the
first-party list and settings update, including both link records. Record
messaging-links and messaging-settings with parity.port_goldens from backend
into ../backend-go/cmd/apidreplay/testdata/<unit>. The link list uses
OMI_MESSAGING_CHANNEL_POLICY or the legacy OMI_MESSAGING_CHANNELS and
OMI_MESSAGING_CHANNELS_UIDS. Named cohorts read rollout_cohorts for OMI_ENV_STAGE.
The kill switch and cohort are shared within one request. Python can reuse
both for 60 seconds across requests. The list never provisions a subscription.
## Connection state

The separate `integration-writes` unit is for the loopback emulator. The registry
requires an explicit selection and `TestIntegrationWritesRequireEmulator` checks
the constructor. DELETE is excluded from routed mode by apid. No rollout
configuration is included.

`TestIntegrationState` in cmd/apidreplay compares the connection reads and
writes, including Apple Health, to Python. Record from backend with

```sh
../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit integration-state --dir ../backend-go/parity/port_goldens/integration-state
```

The adapter merges updates in a fenced transaction. It writes an empty category
map when the device omits the category and keeps unknown fields in a populated
category. The shell bounds PUT bodies to 1 MiB. The task and notification endpoints have separate app-key units.
The memory and conversation endpoints still require their owner projections.

The full-only `integration-url` unit needs Redis, BASE_API_URL and GOOGLE_CLIENT_ID.
It writes the ten-minute state before checking the client ID. The redirect targets
the callback path for google_calendar. TestIntegrationURL in cmd/apidreplay checks the
Google scope order, aliases, configuration errors and state expiry. Record with
the same command as above using integration-url for the unit and directory.

The separate `integration-callback` unit also needs GOOGLE_CLIENT_SECRET.
TestIntegrationCallback compares the complete HTML and the form sent to a
loopback token server. It checks that only a valid state reaches the exchange,
that a consumed state disappears even on a provider error and that a fenced
grant merge preserves unrelated fields. No live credentials are needed for
the tests. Record with the same command using integration-callback.

### Remaining integration dependencies

| Python handler | Dependency |
| --- | --- |
| integration.py lines 230–286, memory list | MemoryService merges two origins, checks suppression and applies the locked preview. memorystore/mcp_page.go:32 emits the MCP-specific projection. |
| integration.py lines 289–562, conversation list and search | The third-party transcript and source disclosure rules require their own projection. conversationviews/developer.go:18 returns cards and capture.go:187 serves the owner. |
| integration.py lines 94–227, memory and conversation creation | Ingestion and processing receipts require the canonical write service. |
| integrations.py lines 258–302, connector synthesis | Requires managed memories generation, usage attribution and provider quota handling. |
| pushd_app_integrations.py lines 234 and 297 | pushdapps sends these requests to Python. Admission requires caller OIDC, bounded background slots, transcript claims and the corresponding delivery workers. |
TestMessagingLinksDisabled in cmd/apidreplay covers the apid configuration
with messaging channels disabled. It compares existing links, defaults and
malformed rows as well as missing authentication and account deletion.
Record unit messaging-links into ../backend-go/cmd/apidreplay/testdata/messaging-links
from backend. Enabled channels still require plan, switch and seat wiring.
